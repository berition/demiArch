#!/usr/bin/env python3
"""demiarch-bar: native GTK3 + gtk-layer-shell bar for Hyprland (demiArch #278).

Replaces Waybar with six edge-anchored Cairo/GTK3 pills (top-left settings + active title +
global app menu, top-center split date/time clock cards, top-right power, bottom-left Apps,
bottom-center workspaces 1..N with spatially ordered inline taskbar and Chrome-style
drag-and-drop, bottom-right SNI system tray + mode/updates/audio/network/Bluetooth/
notifications), exact Hyprland superellipse corners and animated gradient borders,
expanding hover previews with fixed exclusive zone, live in-place matugen reloads,
optional Windows-style auto-hide (off by default), taskbar pill geometry API,
and a low-usage CLI.

CLI usage (also reachable through ~/.config/hypr/bar.sh):
  demiarch-bar.py run                                run the GTK3 + gtk-layer-shell bar
  demiarch-bar.py status [--json]                    current bar state, config, last action
  demiarch-bar.py last                               print the last recorded action
  demiarch-bar.py get [KEY] [--json]                 read one or all settings
  demiarch-bar.py set KEY VALUE [--dry-run] [--json] update a setting without hand-editing
  demiarch-bar.py auto-hide [on|off|status] [--dry-run]  inspect or toggle bar auto-hide
  demiarch-bar.py reload [--dry-run]                 reload palette & settings in-place
  demiarch-bar.py geometry [--address A] [--json]    query taskbar pill screen geometry
  demiarch-bar.py reset [--dry-run]                  reset bar settings to defaults
"""
import signal
import sys

_EARLY_SIGNALS_SEEN = set()

SIG_UPDATES = signal.SIGRTMIN + 8
SIG_MODE = signal.SIGRTMIN + 9
SIG_APPMENU = signal.SIGRTMIN + 10


def install_early_signal_guards():
    """Catch reload/toggle/RT signals before imports/GTK so early signals never kill the bar."""
    def _record(signum, _frame):
        _EARLY_SIGNALS_SEEN.add(signum)

    for sig in (
        signal.SIGUSR1,
        signal.SIGUSR2,
        signal.SIGHUP,
        SIG_UPDATES,
        SIG_MODE,
        SIG_APPMENU,
    ):
        try:
            signal.signal(sig, _record)
        except (OSError, ValueError):
            pass


if __name__ == "__main__" and "run" in sys.argv[1:]:
    install_early_signal_guards()

import argparse
import copy
import ctypes
import datetime
import json
import math
import os
import re
import socket
import stat
import subprocess
import tempfile
import threading
import time
import traceback
import atexit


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

# Visual constants matching Hyprland's rendered window corners (visuals.lua + borders-plus-plus).
# Hyprland draws corners as the superellipse |x/R|^p + |y/R|^p = 1 with p = decoration:rounding_power,
# and scales the configured decoration:rounding by p / 2 ("Make perceived roundness consistent"),
# so rounding = 7 with rounding_power = 10 renders with R = 35px. Using p = 10 with the unscaled
# 7px radius indents the corner by only ~0.47px and looks square; circular arcs (p = 2) keep the
# rounding visible but lose the exponent. The bar therefore uses both the exponent and the scale.
BAR_HEIGHT = 44
PREVIEW_HEADROOM = 196
DEFAULT_HYPR_ROUNDING = 7.0
DEFAULT_HYPR_ROUNDING_POWER = 10.0
# staging saved this rounding_power into bar.json implicitly; without an explicit marker it is
# treated as inherited from Hyprland rather than as a user override.
LEGACY_STAGING_ROUNDING_POWER = 2.0
ROUNDING_POWER_EXPLICIT_KEY = "rounding_power_explicit"
INNER_CARD_GAP = 4.0


def visuals_lua_path():
    installed = os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
        "hypr",
        "visuals.lua",
    )
    if os.path.isfile(installed):
        return installed
    return os.path.join(HERE, "visuals.lua")


def parse_visuals_lua_rounding(path=None):
    """Read decoration.rounding and decoration.rounding_power from visuals.lua."""
    target = path or visuals_lua_path()
    rounding = DEFAULT_HYPR_ROUNDING
    power = DEFAULT_HYPR_ROUNDING_POWER
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return (rounding, power)
    dec_match = re.search(r"\bdecoration\s*=\s*\{(.*?)\n\s*\}", text, re.S)
    scope = dec_match.group(1) if dec_match else text
    m_r = re.search(r"\brounding\s*=\s*([0-9]+(?:\.[0-9]+)?)", scope)
    m_p = re.search(r"\brounding_power\s*=\s*([0-9]+(?:\.[0-9]+)?)", scope)
    if m_r:
        rounding = max(0.0, min(24.0, float(m_r.group(1))))
    if m_p:
        power = max(2.0, min(20.0, float(m_p.group(1))))
    return (rounding, power)


def clamp_bar_border_size(value):
    """Clamp a border width to the range demiarch-bar draws (0 disables the border)."""
    return max(MIN_BAR_BORDER_SIZE, min(MAX_BAR_BORDER_SIZE, float(value)))


def parse_visuals_lua_border_size(path=None):
    """Read general.border_size from visuals.lua, falling back to the shipped default."""
    target = path or visuals_lua_path()
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return BORDER_SIZE
    gen_match = re.search(r"\bgeneral\s*=\s*\{(.*?)\n\s*\}", text, re.S)
    scope = gen_match.group(1) if gen_match else text
    m_b = re.search(r"\bborder_size\s*=\s*([0-9]+(?:\.[0-9]+)?)", scope)
    if not m_b:
        return BORDER_SIZE
    try:
        return clamp_bar_border_size(m_b.group(1))
    except (TypeError, ValueError):
        return BORDER_SIZE


def concentric_inner_card_radii(rounding, inner_gap=INNER_CARD_GAP):
    """Return concentric (big, grouped, ws_grouped) inner card radii for a given outer rounding."""
    r = max(0.0, float(rounding))
    if r <= 0.0:
        return (0, 0, 0)
    r_big = max(1, int(round(r - float(inner_gap))))
    r_grp = max(1, int(round(r_big * 0.6))) if r_big > 1 else r_big
    r_ws = max(1, r_grp)
    return (r_big, r_grp, r_ws)


SUPER_ROUNDING, SUPER_ROUNDING_POWER = parse_visuals_lua_rounding()
BORDER_SIZE = 3.0
# borders-plus-plus draws its extra border at the general border_size (border_size_1 = -1),
# so the outer ring follows the configured border_size (3px by default).
BORDERS_PLUS_PLUS_SIZE = BORDER_SIZE
# border_size follows Hyprland's general:border_size unless bar.json overrides it (#479).
# Older versions saved the whole validated config, including "border_size": 3.0, whenever any
# setting was saved, so a stored 3.0 without "border_size_explicit": true is that legacy
# default and is ignored. Any other stored border_size is a deliberate override, as is 3.0
# with the explicit marker (written by "demiarch-bar set border_size 3").
LEGACY_SAVED_BORDER_SIZE = BORDER_SIZE
BORDER_SIZE_EXPLICIT_KEY = "border_size_explicit"
MIN_BAR_BORDER_SIZE = 0.0
MAX_BAR_BORDER_SIZE = 8.0
# Inactive workspace pills facing a neighbour use a tighter proportional inner radius.
GROUPED_INNER_RADIUS = max(0.0, round(SUPER_ROUNDING * 0.5, 1))
INNER_CARD_BIG_RADIUS, INNER_CARD_GROUPED_RADIUS, INNER_CARD_WS_GROUPED_RADIUS = (
    concentric_inner_card_radii(SUPER_ROUNDING)
)
# borders-plus-plus default extra border color, 0xee000000.
OUTER_RING_COLOR = (0.0, 0.0, 0.0, 0.933)
ACTIVE_WORKSPACE_LIFT_PX = 4
# Minimum height of the bar buttons and cards, written into the bar CSS (#620).
BAR_BUTTON_MIN_HEIGHT_PX = 22
MIN_BAR_HEIGHT = 28
MAX_BAR_HEIGHT = 72
DEFAULT_WORKSPACE_COUNT = 5
MAX_TITLE_LEN = 60
MAX_TASKBAR_TITLE_LEN = 24
MAX_APPMENU_SLOTS = 8
TASKBAR_IGNORE_CLASSES = frozenset({"wofi", "rofi"})
# Floating bar popups (Sound, Bluetooth, Network, Calendar) are classed
# org.demiarch.panel.<anchor> and stay out of the taskbar (#536).
TASKBAR_POPUP_CLASS_PREFIX = "org.demiarch.panel"

NAMESPACE_TOP = "demiarch-bar-top"
NAMESPACE_BOTTOM = "demiarch-bar-bottom"


DEFAULT_PALETTE = {
    "surface": "#131318",
    "container": "#1f1f25",
    "text": "#e4e1e9",
    "muted": "#918f9a",
    "primary": "#c1c1ff",
    "tertiary": "#e9b9d3",
    "on_primary": "#292a60",
    "on_tertiary": "#46263a",
    "urgent": "#ffb4ab",
}

FOLLOW_DRAGGED_WINDOW_MODES = ("never", "empty", "always")
FOLLOW_DRAGGED_WINDOW_DEFAULT = "never"
_FOLLOW_DRAGGED_WINDOW_ALIASES = {
    "never": "never",
    "empty": "empty",
    "when-empty": "empty",
    "when_empty": "empty",
    "always": "always",
}


def normalize_follow_dragged_window(value, default=None):
    """Normalize a follow_dragged_window mode (never, empty, always)."""
    if isinstance(value, str):
        key = value.strip().lower()
        if key in _FOLLOW_DRAGGED_WINDOW_ALIASES:
            return _FOLLOW_DRAGGED_WINDOW_ALIASES[key]
    if default is not None:
        return default
    raise ValueError("follow_dragged_window must be one of: never, empty, always")


def should_follow_dragged_window(
    mode, source_workspace, source_window_count, active_workspace=None
):
    """Return True if dropping a dragged taskbar window should switch to its destination."""
    norm = normalize_follow_dragged_window(mode, default=FOLLOW_DRAGGED_WINDOW_DEFAULT)
    if norm == "always":
        return True
    if norm == "never":
        return False
    if (
        active_workspace is not None
        and source_workspace is not None
        and int(source_workspace) != int(active_workspace)
    ):
        return False
    return int(source_window_count) <= 1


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
    "follow_dragged_window": "never",
    "auto_hide": False,
    "popup_anim": True,
    "popup_dim": True,
    "popup_dim_opacity": 0.20,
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


def resolve_mark_svg_path():
    primary = mark_svg_path()
    if os.path.isfile(primary):
        return primary
    repo_fallback = os.path.normpath(os.path.join(HERE, "..", "waybar", "mark.svg"))
    if os.path.isfile(repo_fallback):
        return repo_fallback
    return None


def minimized_origins_path():
    xdg_run = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_run:
        return os.path.join(xdg_run, "demiarch", "minimized-origins")
    return os.path.join(state_home(), "demiarch", "runtime", "minimized-origins")


def read_minimized_origins(path=None):
    """Read address -> workspace_id mapping written by minimize.sh."""
    target = path or minimized_origins_path()
    origins = {}
    try:
        with open(target, "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split()
                if len(parts) >= 2:
                    addr = parts[0]
                    try:
                        ws_id = int(parts[1])
                    except ValueError:
                        continue
                    if ws_id > 0:
                        origins[addr] = ws_id
    except OSError:
        pass
    return origins


def hide_file_path():
    return os.path.join(config_home(), "hypr", "bar.hide")


def bar_runtime_dir():
    return os.path.join(runtime_dir(), "demiarch-bar")


def unix_signal_add(priority, signum, handler):
    """Register a Unix signal handler on the GLib main loop.

    GLib.unix_signal_add is deprecated in favor of GLibUnix. Depending on the GLib and
    PyGObject versions, GLibUnix exposes the priority-taking call as signal_add or only as
    signal_add_full (signal_add itself takes no priority and is not introspectable).
    Fall back to GLib.unix_signal_add when GLibUnix is unavailable.
    """
    glib_unix = None
    try:
        import gi

        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix as glib_unix
    except (ImportError, ValueError):
        glib_unix = None
    if glib_unix is not None:
        for name in ("signal_add", "signal_add_full"):
            add = getattr(glib_unix, name, None)
            if not callable(add):
                continue
            try:
                return add(priority, signum, handler)
            except TypeError:
                continue
    from gi.repository import GLib

    return GLib.unix_signal_add(priority, signum, handler)


def pid_file_path():
    return os.path.join(bar_runtime_dir(), "pid")


def hidden_state_path():
    return os.path.join(runtime_dir(), "demiarch-bar.hidden")


def geometry_file_path():
    return os.path.join(bar_runtime_dir(), "geometry.json")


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


def _flag(value, default=False):
    """Interpret booleans, numbers, and common on/off strings without treating 'false' as true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "on", "yes", "1"):
            return True
        if low in ("false", "off", "no", "0", ""):
            return False
    return default


def legacy_oled_enabled(cfg):
    """Return the legacy OLED pixel-shift flag from a raw config, or None when absent."""
    if not isinstance(cfg, dict) or "oled" not in cfg:
        return None
    oled = cfg.get("oled")
    if isinstance(oled, dict):
        return _flag(oled.get("enabled", False))
    return _flag(oled, False)


def validate_config(cfg):
    """Clamp and validate a bar config dict, returning a clean normalized copy.

    Legacy OLED pixel-shift settings are migrated: when 'auto_hide' is absent, a legacy
    'oled.enabled' value becomes 'auto_hide'. The stale 'oled' section is always dropped.
    """
    src = cfg if isinstance(cfg, dict) else {}
    merged = _deep_merge(DEFAULT_CONFIG, src)
    merged["bar_height"] = max(MIN_BAR_HEIGHT, min(MAX_BAR_HEIGHT, int(merged.get("bar_height", BAR_HEIGHT))))
    merged["visible"] = bool(merged.get("visible", True))
    merged["show_top"] = bool(merged.get("show_top", True))
    merged["show_bottom"] = bool(merged.get("show_bottom", True))
    merged["edge_flush"] = bool(merged.get("edge_flush", True))
    merged["rounding"] = max(0.0, min(24.0, float(merged.get("rounding", SUPER_ROUNDING))))
    merged["rounding_power"] = max(
        2.0, min(20.0, float(merged.get("rounding_power", SUPER_ROUNDING_POWER)))
    )
    merged["border_size"] = clamp_bar_border_size(merged.get("border_size", BORDER_SIZE))
    merged["outer_border_ring"] = bool(merged.get("outer_border_ring", True))
    merged["animate_border_angle"] = bool(merged.get("animate_border_angle", True))
    merged["hover_previews"] = bool(merged.get("hover_previews", True))
    dim_enabled = merged.get("popup_dim", True)
    merged["popup_dim"] = dim_enabled if isinstance(dim_enabled, bool) else True
    dim_opacity = merged.get("popup_dim_opacity", 0.20)
    try:
        if isinstance(dim_opacity, bool):
            raise ValueError("invalid dim opacity")
        dim_opacity = float(dim_opacity)
        if not math.isfinite(dim_opacity):
            raise ValueError("invalid dim opacity")
    except (TypeError, ValueError):
        dim_opacity = 0.20
    merged["popup_dim_opacity"] = max(0.0, min(1.0, dim_opacity))
    merged["preview_headroom"] = max(
        64, min(360, int(merged.get("preview_headroom", PREVIEW_HEADROOM)))
    )
    merged["spatial_taskbar_order"] = bool(merged.get("spatial_taskbar_order", True))
    merged["chrome_dnd"] = bool(merged.get("chrome_dnd", True))
    merged["popup_anim"] = bool(merged.get("popup_anim", True))
    merged["follow_dragged_window"] = normalize_follow_dragged_window(
        merged.get("follow_dragged_window"), default=FOLLOW_DRAGGED_WINDOW_DEFAULT
    )

    legacy = legacy_oled_enabled(src)
    if "auto_hide" in src:
        merged["auto_hide"] = _flag(src.get("auto_hide"), False)
    elif legacy is not None:
        merged["auto_hide"] = legacy
    else:
        merged["auto_hide"] = False
    merged.pop("oled", None)
    return merged


def _extract_hypr_option_number(payload):
    if not isinstance(payload, dict):
        return None
    for key in ("float", "int"):
        val = payload.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
    return None


def read_hyprland_rounding(visuals_path=None):
    """Read live decoration:rounding and decoration:rounding_power from hyprctl, else visuals.lua."""
    fallback_r, fallback_p = parse_visuals_lua_rounding(visuals_path)
    live_r = _extract_hypr_option_number(hyprctl_json(["getoption", "decoration:rounding"]))
    live_p = _extract_hypr_option_number(hyprctl_json(["getoption", "decoration:rounding_power"]))
    rounding = fallback_r if live_r is None else max(0.0, min(24.0, live_r))
    power = fallback_p if live_p is None else max(2.0, min(20.0, live_p))
    return (rounding, power)


def read_hyprland_border_size(visuals_path=None):
    """Read live general:border_size from hyprctl, else visuals.lua, else the default (3)."""
    live = _extract_hypr_option_number(hyprctl_json(["getoption", "general:border_size"]))
    if live is None or not math.isfinite(live):
        return parse_visuals_lua_border_size(visuals_path)
    return clamp_bar_border_size(live)


def hyprland_corner_radius(radius, power):
    """Scale a configured corner radius the way Hyprland renders it: radius * rounding_power / 2.

    Hyprland's CWindowPresentation::rounding() multiplies decoration:rounding by
    rounding_power / 2 before the superellipse of exponent rounding_power is drawn, which keeps
    the visible corner size similar across exponents. Square corners (radius 0) stay square.
    """
    r = max(0.0, float(radius))
    if r <= 0.0:
        return 0.0
    return r * max(2.0, float(power)) / 2.0


def hyprland_corner_radii(radii, power):
    """Apply hyprland_corner_radius() to each (tl, tr, br, bl) corner radius."""
    return tuple(hyprland_corner_radius(r, power) for r in radii)


def load_config(path=None, resolve_hyprland=False, visuals_path=None):
    target = path or bar_config_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    # Raw file contents, before legacy keys are dropped or Hyprland values are filled in.
    raw = dict(data)
    data = dict(data)
    # rounding_power follows Hyprland unless bar.json overrides it explicitly. staging wrote the
    # whole validated config, including "rounding_power": 2.0, whenever any setting was saved, so a
    # stored 2.0 without "rounding_power_explicit": true is that legacy default and is ignored.
    # Any other stored rounding_power is a deliberate override, as is 2.0 with the explicit marker
    # (written by "demiarch-bar set rounding_power 2").
    power_explicit = bool(data.get(ROUNDING_POWER_EXPLICIT_KEY, False))
    legacy_power = False
    if "rounding_power" in data and not power_explicit:
        try:
            legacy_power = abs(float(data["rounding_power"]) - LEGACY_STAGING_ROUNDING_POWER) < 1e-9
        except (TypeError, ValueError):
            legacy_power = False
    if legacy_power:
        data.pop("rounding_power", None)
    if resolve_hyprland and ("rounding" not in data or "rounding_power" not in data):
        hypr_r, hypr_p = read_hyprland_rounding(visuals_path=visuals_path)
        data.setdefault("rounding", hypr_r)
        data.setdefault("rounding_power", hypr_p)
    # border_size follows Hyprland's general:border_size unless bar.json overrides it.
    if not _border_size_override_explicit(data):
        data.pop("border_size", None)
        data.pop(BORDER_SIZE_EXPLICIT_KEY, None)
        if resolve_hyprland:
            data["border_size"] = read_hyprland_border_size(visuals_path=visuals_path)
    clean = validate_config(data)
    if "oled" in data and os.path.isfile(target):
        # Persist the OLED -> auto-hide migration so stale OLED keys do not linger on disk.
        try:
            _atomic_write_text(
                target, json.dumps(_config_for_disk(clean, raw), indent=2, sort_keys=True) + "\n"
            )
        except OSError:
            pass
    return clean


def reduced_effects_active():
    """True while the Reduced Effects / Low-Power preset (#531) is on.

    The state is ~/.config/demiarch/reduced-effects.json, written by hyprland-settings.py.
    A missing, unreadable, or symlinked file means off.
    """
    path = os.path.join(config_home(), "demiarch", "reduced-effects.json")
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            return False
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("enabled") is True


def apply_reduced_effects(cfg):
    """Pause the bar's continuous border rotation while Reduced Effects is on (#531).

    Only the in-memory config changes; bar.json keeps the user's animate_border_angle.
    """
    if reduced_effects_active() and cfg.get("animate_border_angle", True):
        cfg = dict(cfg)
        cfg["animate_border_angle"] = False
    return cfg


def _read_config_file(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _rounding_override_explicit(disk, key):
    """Whether bar.json on disk holds an explicit override for rounding or rounding_power."""
    if key not in disk:
        return False
    if bool(disk.get(key + "_explicit", False)):
        return True
    if key == "rounding_power":
        try:
            # staging persisted 2.0 implicitly; any other value was chosen deliberately.
            return abs(float(disk[key]) - LEGACY_STAGING_ROUNDING_POWER) >= 1e-9
        except (TypeError, ValueError):
            return False
    # staging saved the resolved rounding, which matches Hyprland's current rounding unless the
    # file was hand-edited. Keep a stored rounding only when it differs from that value, or when
    # "demiarch-bar set rounding" marked it explicit.
    try:
        stored = float(disk[key])
    except (TypeError, ValueError):
        return False
    implicit = read_hyprland_rounding()[0]
    return abs(stored - implicit) >= 1e-9


def _border_size_override_explicit(disk):
    """Whether bar.json on disk holds an explicit border_size override."""
    if not isinstance(disk, dict) or "border_size" not in disk:
        return False
    if bool(disk.get(BORDER_SIZE_EXPLICIT_KEY, False)):
        return True
    try:
        # Older versions persisted 3.0 implicitly; any other value was chosen deliberately.
        return abs(float(disk["border_size"]) - LEGACY_SAVED_BORDER_SIZE) >= 1e-9
    except (TypeError, ValueError):
        return False


def _config_for_disk(clean, previous):
    """Return the config to write, omitting rounding keys that are not explicit overrides.

    previous is the config currently on disk. Implicit rounding_power is left out so Hyprland's
    rounding_power keeps applying; explicit overrides and their "*_explicit" markers are kept.
    rounding is kept when it was set explicitly or differs from Hyprland's current rounding, so a
    hand-edited value survives an unrelated save while a legacy staging "rounding": 7.0 does not
    pin the default.
    """
    out = dict(clean)
    previous = previous if isinstance(previous, dict) else {}
    for key in ("rounding", "rounding_power"):
        marker = key + "_explicit"
        if _rounding_override_explicit(previous, key) or bool(clean.get(marker, False)):
            if bool(previous.get(marker, False)) or bool(clean.get(marker, False)):
                out[marker] = True
            else:
                out.pop(marker, None)
        else:
            out.pop(key, None)
            out.pop(marker, None)
    # border_size is kept only as an explicit override so Hyprland's general:border_size keeps
    # applying; a legacy saved 3.0 is dropped on the next save.
    if _border_size_override_explicit(previous) or bool(clean.get(BORDER_SIZE_EXPLICIT_KEY, False)):
        if bool(previous.get(BORDER_SIZE_EXPLICIT_KEY, False)) or bool(
            clean.get(BORDER_SIZE_EXPLICIT_KEY, False)
        ):
            out[BORDER_SIZE_EXPLICIT_KEY] = True
        else:
            out.pop(BORDER_SIZE_EXPLICIT_KEY, None)
    else:
        out.pop("border_size", None)
        out.pop(BORDER_SIZE_EXPLICIT_KEY, None)
    return out


def save_config(cfg, path=None, explicit_keys=()):
    """Save bar settings without persisting an implicit rounding_power or border_size.

    explicit_keys names rounding or border_size keys the user just set ("demiarch-bar set
    rounding_power ..."); those are written together with a "<key>_explicit": true marker.
    Overrides already explicit in the file on disk are preserved.
    """
    target = path or bar_config_path()
    clean = validate_config(cfg)
    previous = _read_config_file(target)
    for key in explicit_keys:
        if key in ("rounding", "rounding_power", "border_size"):
            previous[key] = clean[key]
            previous[key + "_explicit"] = True
            clean[key + "_explicit"] = True
    _atomic_write_text(
        target, json.dumps(_config_for_disk(clean, previous), indent=2, sort_keys=True) + "\n"
    )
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



def _import_demiarch_gtk():
    """Import the shared demiarch_gtk helpers (tooltip borders, #493), or None."""
    try:
        import demiarch_gtk

        return demiarch_gtk
    except Exception:
        return None


def bar_tooltip_border_settings(cfg=None):
    """Border settings for bar tooltips and the taskbar hover preview (#493).

    Width and radius are the bar's effective border_size and rounding, which follow
    Hyprland's general:border_size and decoration:rounding unless bar.json overrides them.
    The color is a saved general:col.active_border override (first gradient stop), or None
    to use the theme @primary.
    """
    cfg = cfg or {}
    dg = _import_demiarch_gtk()
    if dg is not None and hasattr(dg, "tooltip_border_settings"):
        return dg.tooltip_border_settings(
            border_size=cfg.get("border_size", BORDER_SIZE),
            rounding=cfg.get("rounding", SUPER_ROUNDING),
        )
    try:
        width = max(0.0, float(cfg.get("border_size", BORDER_SIZE)))
    except (TypeError, ValueError):
        width = BORDER_SIZE
    try:
        radius = max(0.0, float(cfg.get("rounding", SUPER_ROUNDING)))
    except (TypeError, ValueError):
        radius = SUPER_ROUNDING
    return {"border_size": width, "rounding": radius, "color": None}


def _tooltip_border_css(settings, selectors):
    dg = _import_demiarch_gtk()
    if dg is not None and hasattr(dg, "tooltip_border_css"):
        return dg.tooltip_border_css(settings, selectors=selectors).rstrip("\n")

    def px(value):
        value = max(0.0, float(value))
        if abs(value - round(value)) < 1e-9:
            return str(int(round(value)))
        return ("%.2f" % value).rstrip("0").rstrip(".")

    color = settings.get("color") or "@primary"
    body = (
        " {\n"
        "  border: " + px(settings["border_size"]) + "px solid " + color + ";\n"
        "  border-radius: " + px(settings["rounding"]) + "px;\n"
        "}\n"
    )
    return "".join(selector + body for selector in selectors).rstrip("\n")


# GTK3 places a GtkTooltipWindow's child GtkBox 6px inside the window edge whatever the
# window border width (measured under Xvfb with GTK 3.24), so the child needs this margin to
# sit directly against the outer ring.
TOOLTIP_CHILD_INSET_PX = 6.0


def _css_px(value):
    value = float(value)
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return ("%.2f" % value).rstrip("0").rstrip(".")


def bar_tooltip_outer_ring_css(cfg, settings):
    """Secondary outer black ring for bar tooltips, matching the bar's outer ring (#582).

    The ring is the border of the tooltip window (tooltip / tooltip.background), with the
    outer corner radius grown by the ring width so it stays concentric with the primary
    border. The primary border, background and content move to the tooltip's child box
    (tooltip > box). Returns "" when the outer ring is off or has zero width, which keeps
    the single primary border on the tooltip window.
    """
    cfg = cfg or {}
    if not bool(cfg.get("outer_border_ring", True)):
        return ""
    ring = outer_ring_width(cfg)
    if ring <= 0:
        return ""
    radius = max(0.0, float(settings["rounding"]))
    outer_radius = radius + ring if radius > 0 else 0.0
    red, green, blue, alpha = OUTER_RING_COLOR
    color = "rgba(%d, %d, %d, %s)" % (
        round(red * 255),
        round(green * 255),
        round(blue * 255),
        ("%.3f" % alpha).rstrip("0").rstrip("."),
    )
    inner = _tooltip_border_css(settings, ("tooltip > box", "tooltip.background > box"))
    margin = ring - TOOLTIP_CHILD_INSET_PX
    return (
        "\ntooltip,\ntooltip.background {\n"
        "  background-color: transparent;\n"
        "  border: " + _css_px(ring) + "px solid " + color + ";\n"
        "  border-radius: " + _css_px(outer_radius) + "px;\n"
        "  padding: 0;\n"
        "}\n\n"
        + inner + "\n"
        "\ntooltip > box,\ntooltip.background > box {\n"
        "  background-color: @container;\n"
        "  margin: " + _css_px(margin) + "px;\n"
        "}\n"
    )


def build_bar_css(palette, cfg=None):
    """Generate GTK3 CSS matching Waybar styling with concentric inner card corners."""
    p = dict(DEFAULT_PALETTE)
    p.update(palette or {})
    rounding = (cfg or {}).get("rounding", SUPER_ROUNDING)
    r_big, r_grp, r_ws = concentric_inner_card_radii(rounding)
    ws_group_pad = workspace_group_padding(cfg)
    tooltip_settings = bar_tooltip_border_settings(cfg)
    tooltip_borders = _tooltip_border_css(tooltip_settings, ("tooltip", "tooltip.background"))
    tooltip_borders += bar_tooltip_outer_ring_css(cfg, tooltip_settings)
    preview_borders = _tooltip_border_css(tooltip_settings, ("window.demiarch-preview-window",))
    return f"""
@define-color surface {p['surface']};
@define-color container {p['container']};
@define-color text {p['text']};
@define-color muted {p['muted']};
@define-color primary {p['primary']};
@define-color tertiary {p['tertiary']};
@define-color on_primary {p['on_primary']};
@define-color on_tertiary {p['on_tertiary']};
@define-color urgent {p['urgent']};

* {{
  font-family: "Maple Mono NF", "JetBrainsMono Nerd Font", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 14px;
  min-height: 0;
  min-width: 0;
}}

window.demiarch-bar-window {{
  background-color: transparent;
  color: @text;
}}

tooltip {{
  background-color: @container;
  color: @text;
}}

tooltip.background {{
  background-color: @container;
  color: @text;
}}

{tooltip_borders}

tooltip label {{
  color: @text;
}}

menu,
.menu,
.context-menu {{
  background-color: @container;
  color: @text;
  border: 1px solid alpha(@primary, 0.35);
  border-radius: 8px;
  padding: 4px 0;
}}

menu menuitem,
.menu menuitem,
.context-menu menuitem,
menuitem {{
  background-color: transparent;
  color: @text;
  padding: 4px 10px;
}}

menu menuitem:hover,
.menu menuitem:hover,
.context-menu menuitem:hover,
menuitem:hover,
menuitem:selected {{
  background-color: alpha(@primary, 0.25);
  color: @text;
}}

menu menuitem:disabled,
.menu menuitem:disabled,
.context-menu menuitem:disabled,
menuitem:disabled {{
  background-color: transparent;
  color: @muted;
}}

menu separator,
.menu separator,
.context-menu separator,
separator {{
  background-color: alpha(@text, 0.2);
  min-height: 1px;
  margin: 4px 6px;
}}

/* Tray right-click menus are layer-shell windows built from the dbusmenu layout (#397). */
window.demiarch-tray-menu-window {{
  background-color: transparent;
}}

.demiarch-tray-menu {{
  background-color: alpha(@container, 0.88);
  color: @text;
  border: 1px solid alpha(@primary, 0.35);
  border-radius: 8px;
  padding: 4px 0;
}}

.demiarch-tray-menu scrolledwindow,
.demiarch-tray-menu viewport {{
  background-color: transparent;
  border: none;
}}

button.demiarch-tray-menu-item {{
  background-color: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
  text-shadow: none;
  color: @text;
  padding: 4px 10px;
  margin: 0 4px;
  min-height: {BAR_BUTTON_MIN_HEIGHT_PX}px;
  min-width: 0;
  border-radius: 4px;
}}

button.demiarch-tray-menu-item:hover,
button.demiarch-tray-menu-item.submenu-open {{
  background-color: alpha(@primary, 0.25);
  color: @text;
}}

button.demiarch-tray-menu-item:disabled,
button.demiarch-tray-menu-item:disabled label {{
  background-color: transparent;
  color: @muted;
}}

.demiarch-tray-menu-item label {{
  color: inherit;
}}

.demiarch-tray-menu-indicator {{
  color: @primary;
  min-width: 14px;
}}

.demiarch-tray-menu separator {{
  background-color: alpha(@text, 0.2);
  min-height: 1px;
  margin: 4px 6px;
}}

.demiarch-pill-content {{
  background-color: transparent;
  color: @text;
}}

/* Base button reset */
.demiarch-btn {{
  background-color: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
  text-shadow: none;
  color: @surface;
  padding: 0 10px;
  margin: 0;
  min-height: {BAR_BUTTON_MIN_HEIGHT_PX}px;
  min-width: 0;
}}

/* Waybar pastel gradient inner card */
.demiarch-grad-card {{
  background-color: transparent;
  background-image: linear-gradient(45deg, @primary, @tertiary);
  color: @surface;
  border: none;
  box-shadow: none;
  text-shadow: none;
  padding: 0 10px;
  margin: 0;
  min-height: {BAR_BUTTON_MIN_HEIGHT_PX}px;
  min-width: 0;
}}

.demiarch-grad-card label {{
  color: inherit;
}}

.demiarch-btn.demiarch-grad-card:hover {{
  background-color: transparent;
  background-image: linear-gradient(45deg, @tertiary, @primary);
}}

/* Top-left pill cards (settings, window title, global app menu) */
.demiarch-top-left-card {{
  border-radius: 0 0 {r_grp}px {r_grp}px;
}}

.demiarch-top-left-card.card-pos-first {{
  border-radius: 0 0 {r_grp}px 0;
}}

.demiarch-top-left-card.card-pos-last {{
  border-radius: 0 0 {r_big}px {r_grp}px;
}}

.demiarch-top-left-card.card-pos-single {{
  border-radius: 0 0 {r_big}px 0;
}}

.demiarch-settings-btn {{
  font-weight: 700;
  color: @surface;
}}

.demiarch-title-card {{
  padding: 0 10px;
}}

.demiarch-appmenu-btn {{
  padding: 0 8px;
}}

/* Top-center split clock cards */
.demiarch-clock-date,
.demiarch-clock-time {{
  padding: 0 10px;
  margin: 0;
  min-height: {BAR_BUTTON_MIN_HEIGHT_PX}px;
  min-width: 0;
}}

.demiarch-clock-date {{
  border-radius: 0 0 {r_grp}px {r_big}px;
}}

.demiarch-clock-time {{
  border-radius: 0 0 {r_big}px {r_grp}px;
}}

/* Top-right power card */
.demiarch-power-btn {{
  border-radius: 0 0 0 {r_big}px;
}}

/* Bottom-left Apps button */
.demiarch-apps-btn {{
  min-width: 51px;
  min-height: {BAR_BUTTON_MIN_HEIGHT_PX}px;
  padding: 0;
  margin: 0;
  border: none;
  border-radius: 0 {r_big}px 0 0;
  box-shadow: none;
  text-shadow: none;
  color: @surface;
  background-color: transparent;
  background-image: linear-gradient(45deg, @primary, @tertiary);
  font-weight: 700;
}}

.demiarch-apps-btn:hover {{
  background-image: linear-gradient(45deg, @tertiary, @primary);
}}

/* Bottom-center per-workspace pills: border + ring frame plus a 4px dark gap on top/sides,
   4px gap on the bottom screen edge */
.demiarch-ws-group {{
  margin: 0;
  padding: {ws_group_pad}px {ws_group_pad}px 4px {ws_group_pad}px;
}}

.demiarch-ws-group.drag-hover {{
  background-color: alpha(@primary, 0.22);
}}

/* Empty workspace number card */
.demiarch-ws-num {{
  background-color: transparent;
  background-image: linear-gradient(45deg, @primary, @tertiary);
  color: @container;
  padding: 0 10px;
  margin: 0;
  min-height: {BAR_BUTTON_MIN_HEIGHT_PX}px;
  border-radius: {r_ws}px {r_ws}px 0 0;
}}

.demiarch-ws-num:hover {{
  background-image: linear-gradient(45deg, @tertiary, @primary);
}}

.demiarch-ws-num.active {{
  background-image: linear-gradient(45deg, @tertiary, @primary);
  color: @surface;
  font-weight: 700;
}}

.demiarch-ws-num.urgent {{
  color: @urgent;
  font-weight: 700;
}}

/* Inline taskbar window cards: inactive cards dimmed 40% toward @surface, active card full bright */
.demiarch-card {{
  background-color: transparent;
  background-image: linear-gradient(alpha(@surface, 0.4), alpha(@surface, 0.4)),
    linear-gradient(45deg, @primary, @tertiary);
  box-shadow: none;
  color: @surface;
  border: none;
  border-radius: {r_grp}px {r_grp}px 0 0;
  padding: 0 10px;
  margin: 0;
  min-height: {BAR_BUTTON_MIN_HEIGHT_PX}px;
}}

.demiarch-card label {{
  color: inherit;
}}

.demiarch-card:hover {{
  background-color: transparent;
  background-image: linear-gradient(alpha(@surface, 0.4), alpha(@surface, 0.4)),
    linear-gradient(45deg, @tertiary, @primary);
}}

.demiarch-card.active {{
  background-color: transparent;
  background-image: linear-gradient(45deg, @primary, @tertiary);
  box-shadow: inset 0 -2px @surface;
  color: @surface;
}}

.demiarch-card.active:hover {{
  background-color: transparent;
  background-image: linear-gradient(45deg, @tertiary, @primary);
  box-shadow: inset 0 -2px @surface;
}}

.demiarch-card.urgent {{
  color: @urgent;
  font-weight: 700;
}}

.demiarch-card.minimized {{
  opacity: 0.62;
}}

.demiarch-card.drag-source-ghost {{
  opacity: 0.26;
  box-shadow: inset 0 0 0 1px alpha(@primary, 0.65);
}}

/* Per-corner rounding for workspace number & taskbar window cards */
.ws-card-tl-big {{
  border-top-left-radius: {r_big}px;
}}

.ws-card-tl-ws {{
  border-top-left-radius: {r_ws}px;
}}

.ws-card-tl-mid {{
  border-top-left-radius: {r_grp}px;
}}

.ws-card-tr-big {{
  border-top-right-radius: {r_big}px;
}}

.ws-card-tr-ws {{
  border-top-right-radius: {r_ws}px;
}}

.ws-card-tr-mid {{
  border-top-right-radius: {r_grp}px;
}}

.demiarch-ws-drop-new {{
  color: @muted;
  border: 1px dashed alpha(@primary, 0.45);
  border-radius: {r_grp}px {r_grp}px 0 0;
  padding: 0 8px;
  margin: 0;
}}

.demiarch-ws-drop-new.hover {{
  color: @primary;
  border-color: @primary;
  background-color: alpha(@primary, 0.18);
}}

/* Bottom-right status cards */
.demiarch-bot-right-card {{
  border-radius: {r_grp}px {r_grp}px 0 0;
}}

.demiarch-bot-right-card.card-pos-first {{
  border-radius: {r_big}px {r_grp}px 0 0;
}}

.demiarch-bot-right-card.card-pos-last {{
  border-radius: {r_grp}px 0 0 0;
}}

.demiarch-bot-right-card.card-pos-single {{
  border-radius: {r_big}px 0 0 0;
}}

.demiarch-status-muted {{
  color: @container;
}}

.demiarch-status-pending {{
  color: @surface;
  font-weight: 700;
}}

.demiarch-status-urgent {{
  color: @urgent;
  font-weight: 700;
}}

/* Tray sits transparent directly on the dark outer pill, matching Waybar */
.demiarch-tray-box,
.demiarch-tray-box:hover,
.demiarch-tray-item,
.demiarch-tray-item:hover {{
  background-color: transparent;
  background-image: none;
  padding: 0 2px;
}}

.demiarch-notif-dnd {{
  color: @container;
}}

.demiarch-notif-unread {{
  color: @surface;
  font-weight: 700;
}}

window.demiarch-preview-window {{
  background-color: alpha(@surface, 0.96);
  color: @text;
}}

{preview_borders}

.demiarch-preview-box {{
  padding: 8px 12px;
}}

.demiarch-preview-title {{
  font-weight: 700;
  color: @text;
}}

.demiarch-preview-meta {{
  color: @muted;
  font-size: 11px;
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


# Clock settings (#663) are read once and again only when the bar is told to reload.
_CLOCK_CACHE = None


def reload_clock_cache():
    """Read clock.json and, for the Locale date style, the locale formats into the cache."""
    global _CLOCK_CACHE
    try:
        import clock_format
        settings = clock_format.load_settings()
        locale = None
        if settings.get("date_style") == "locale":
            locale = clock_format.locale_formats()
        _CLOCK_CACHE = (clock_format, settings, locale)
    except Exception:
        _CLOCK_CACHE = False
    return _CLOCK_CACHE


def _clock_cards(dt):
    """Both cards through clock_format.py (#663); None when the helper is unavailable."""
    try:
        cache = _CLOCK_CACHE if _CLOCK_CACHE is not None else reload_clock_cache()
        if not cache:
            return None
        clock_format, settings, locale = cache
        if settings == clock_format.DEFAULTS:
            return None  # the original formatting below keeps the default output unchanged
        return clock_format.format_bar_cards(
            dt, settings, locale=lambda: locale if locale is not None else ("day", False))
    except Exception:
        return None


def format_date_card(now=None):
    """Format the top-center date card: English with ordinal day (#282) unless set (#663)."""
    dt = _resolve_clock_now(now)
    cards = _clock_cards(dt)
    if cards is not None:
        return cards[0]
    weekday = _WEEKDAYS_EN[dt.weekday()]
    month = _MONTHS_EN[dt.month]
    return f"{weekday}, {month} {ordinal_day(dt.day)}, {dt.year}"


def format_time_card(now=None):
    """Format the top-center time card: 24-hour HH:MM:SS (#282) unless set (#663)."""
    dt = _resolve_clock_now(now)
    cards = _clock_cards(dt)
    if cards is not None:
        return cards[1]
    return dt.strftime("%H:%M:%S")


def format_clock_cards(now=None):
    """Return (date_text, time_text) for the split clock pill."""
    dt = _resolve_clock_now(now)
    cards = _clock_cards(dt)
    if cards is not None:
        return cards
    weekday = _WEEKDAYS_EN[dt.weekday()]
    month = _MONTHS_EN[dt.month]
    return (f"{weekday}, {month} {ordinal_day(dt.day)}, {dt.year}", dt.strftime("%H:%M:%S"))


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


def fit_corner_radii(w, h, radii):
    """Clamp (tl, tr, br, bl) radii so neighbouring corners never overlap along an edge.

    Each edge limits the sum of its two corner radii to the edge length, like CSS border-radius.
    A corner whose neighbour on an edge is square may therefore use the full edge length, which
    lets edge-flush bar pills keep Hyprland's scaled squircle radius (35px at rounding 7,
    rounding_power 10) on a 44px tall pill instead of cutting it to half the height.
    """
    tl, tr, br, bl = [max(0.0, float(r)) for r in radii]
    w = max(0.0, float(w))
    h = max(0.0, float(h))
    factor = 1.0
    for a, b, limit in ((tl, tr, w), (bl, br, w), (tl, bl, h), (tr, br, h)):
        total = a + b
        if total > limit and total > 0.0:
            factor = min(factor, limit / total)
    return (tl * factor, tr * factor, br * factor, bl * factor)


def rounded_rect_points(x, y, w, h, radii, power=SUPER_ROUNDING_POWER, segments=10):
    """Return polygon points for a rectangle with per-corner superellipse radii (tl, tr, br, bl)."""
    tl, tr, br, bl = fit_corner_radii(w, h, radii)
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


def workspace_pill_corner_radii(
    index, count, active=False, rounding=SUPER_ROUNDING, edge_flush=True
):
    """Return (tl, tr, br, bl) radii for one per-workspace pill in the bottom centre row.

    Bottom corners stay square when edge_flush is True. Inactive pills use the tighter
    GROUPED_INNER_RADIUS on top corners facing a neighbouring pill and the normal rounding
    on the ends of the row; the active pill is lifted above its neighbours, so both of its
    top corners use the normal rounding.
    """
    r = float(rounding)
    g = min(r, GROUPED_INNER_RADIUS)
    first = index <= 0
    last = index >= count - 1
    tl = r if (active or first) else g
    tr = r if (active or last) else g
    if not edge_flush:
        return (tl, tr, r, r)
    return (tl, tr, 0.0, 0.0)


def concentric_outer_radii(radii, ring_offset):
    """Expand each non-zero corner radius by ring_offset so the outer ring stays concentric."""
    off = max(0.0, float(ring_offset))
    return tuple((float(r) + off) if float(r) > 0.0 else 0.0 for r in radii)


def outer_ring_width(cfg):
    """Outer borders-plus-plus ring width: the configured border_size."""
    return max(0.0, float((cfg or {}).get("border_size", BORDER_SIZE)))


def pill_border_gradient_colors(palette, active=False):
    """Gradient endpoints for a pill's border: primary/tertiary when active, else on_primary/on_tertiary."""
    pal = palette or {}
    if active:
        return (
            pal.get("primary", DEFAULT_PALETTE["primary"]),
            pal.get("tertiary", DEFAULT_PALETTE["tertiary"]),
        )
    return (
        pal.get("on_primary", DEFAULT_PALETTE["on_primary"]),
        pal.get("on_tertiary", DEFAULT_PALETTE["on_tertiary"]),
    )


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


# ───────────────────────────────────────────────────────── Bar Auto-Hide ──

AUTO_HIDE_IDLE_SEC = 0.7
AUTO_HIDE_ANIM_SEC = 0.22
AUTO_HIDE_TRIGGER_PX = 2
AUTO_HIDE_POLL_MS = 400

# Layer namespaces of bar menus and panels. Read from `hyprctl layers -j`, so menu
# implementations do not need changes.
BAR_PANEL_NAMESPACES = frozenset(
    {
        "demiarch-menu",
        "demiarch-menu-backdrop",
        "demiarch-app-launcher",
        "demiarch-bar-panel",
        "demiarch-bar-panel-backdrop",
        "demiarch-calendar",
        "demiarch-updater",
        "swaync-control-center",
    }
)


def ease_out_cubic(t):
    """Ease-out curve for auto-hide slide and fade. t is clamped to [0, 1]."""
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def auto_hide_progress(start_progress, target_progress, elapsed_sec, duration_sec=AUTO_HIDE_ANIM_SEC):
    """Interpolate hide progress (0 revealed, 1 hidden) with an ease-out curve."""
    start = max(0.0, min(1.0, float(start_progress)))
    target = max(0.0, min(1.0, float(target_progress)))
    if duration_sec <= 0:
        return target
    t = ease_out_cubic(float(elapsed_sec) / float(duration_sec))
    return start + (target - start) * t


def compute_bar_exclusive_zone(cfg):
    """Exclusive zone in px. Auto-hide reserves no space so windows can use the full monitor."""
    if bool((cfg or {}).get("auto_hide", False)):
        return 0
    return int((cfg or {}).get("bar_height", BAR_HEIGHT))


def auto_hide_should_stay_revealed(
    pointer_inside=False,
    menu_open=False,
    drag_active=False,
    preview_visible=False,
):
    """Keep a bar edge revealed while hovered, while a panel is open, or during a drag."""
    return bool(pointer_inside or menu_open or drag_active or preview_visible)


def auto_hide_layer_margin(progress, bar_height):
    """Layer-shell margin on the anchored edge. Negative values slide the surface off-screen."""
    progress = max(0.0, min(1.0, float(progress)))
    return -int(round(progress * max(0, int(bar_height))))


def auto_hide_opacity(progress):
    """Fade alongside the slide; fully hidden bars are transparent."""
    progress = max(0.0, min(1.0, float(progress)))
    return max(0.0, 1.0 - progress)


def collect_layer_namespaces(layers):
    """Collect layer-shell namespaces from `hyprctl layers -j` output."""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            ns = node.get("namespace")
            if isinstance(ns, str) and ns:
                found.add(ns)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(layers)
    return found


def bar_panel_is_open(layers, namespaces=BAR_PANEL_NAMESPACES):
    """True when a bar menu, launcher, calendar, updater, or panel layer is mapped."""
    return bool(collect_layer_namespaces(layers) & set(namespaces))


def bar_popup_window_is_open(clients):
    """True when a floating bar popup window (Sound, Bluetooth, Network, Calendar) is mapped."""
    for c in clients or ():
        if isinstance(c, dict) and c.get("mapped", True) and is_bar_popup_class(c.get("class")):
            return True
    return False


def read_bar_panel_open():
    """Query Hyprland layers and clients; failures count as no panel open.

    Bar menus, the launcher, the updater and swaync are layer surfaces. The Sound,
    Bluetooth, Network and Calendar popups are floating windows (#536), so mapped
    clients with their popup class count as an open panel too.
    """
    data = hyprctl_json(["layers"], timeout=1.0)
    if data is not None and bar_panel_is_open(data):
        return True
    clients = hyprctl_json(["clients"], timeout=1.0)
    return bar_popup_window_is_open(clients)


class AutoHideEdge:
    """Per-edge auto-hide state: revealed progress, pointer, and idle deadline."""

    def __init__(self):
        self.progress = 0.0
        self.target = 0.0
        self.anim_from = 0.0
        self.anim_started = None
        self.pointer_inside = False
        self.pointer_sources = set()
        self.idle_since = None
        self.hidden = False

    def reset_revealed(self):
        self.progress = 0.0
        self.target = 0.0
        self.anim_from = 0.0
        self.anim_started = None
        self.idle_since = None
        self.hidden = False

    def set_pointer(self, inside, source="bar"):
        """Track pointer presence per source so a hidden trigger cannot clear bar hover."""
        if inside:
            self.pointer_sources.add(source)
        else:
            self.pointer_sources.discard(source)
        self.pointer_inside = bool(self.pointer_sources)
        if self.pointer_inside:
            self.idle_since = None

    def update(
        self,
        now,
        hold=False,
        enabled=True,
        idle_sec=AUTO_HIDE_IDLE_SEC,
        anim_sec=AUTO_HIDE_ANIM_SEC,
    ):
        """Advance state. Returns current progress (0 revealed, 1 hidden)."""
        if not enabled:
            self.reset_revealed()
            return 0.0
        stay = auto_hide_should_stay_revealed(pointer_inside=self.pointer_inside, menu_open=hold)
        if stay:
            self.idle_since = None
            desired = 0.0
        else:
            if self.idle_since is None:
                self.idle_since = now
            if (now - self.idle_since) >= idle_sec:
                desired = 1.0
            else:
                desired = 0.0 if self.target < 1.0 else self.target
                if self.progress < 0.999 and self.target < 1.0:
                    desired = 0.0
        if desired != self.target:
            # Re-entering while hiding reverses from the current progress.
            self.target = desired
            self.anim_from = self.progress
            self.anim_started = now
        if self.anim_started is not None:
            elapsed = max(0.0, now - self.anim_started)
            self.progress = auto_hide_progress(self.anim_from, self.target, elapsed, anim_sec)
            if elapsed >= anim_sec:
                self.progress = self.target
                self.anim_started = None
        self.hidden = self.progress >= 0.999
        return self.progress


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


def is_bar_popup_class(cls):
    """True for a floating bar popup class: org.demiarch.panel or org.demiarch.panel.<name>."""
    cls = (cls or "").strip().lower()
    return cls == TASKBAR_POPUP_CLASS_PREFIX or cls.startswith(TASKBAR_POPUP_CLASS_PREFIX + ".")


def filter_taskbar_clients(clients, ignore_classes=TASKBAR_IGNORE_CLASSES):
    """Filter Hyprland clients -j entries down to taskbar-eligible windows."""
    result = []
    for c in clients or ():
        if not isinstance(c, dict):
            continue
        if not c.get("mapped", True):
            continue
        cls = (c.get("class") or "").strip().lower()
        if cls in ignore_classes or is_bar_popup_class(cls):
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


def group_clients_by_workspace(
    clients,
    workspace_count=DEFAULT_WORKSPACE_COUNT,
    spatial=True,
    remembered_workspaces=None,
    default_minimized_workspace=1,
):
    """Group taskbar clients into ordered workspace buckets {ws_id: [clients...]}.

    Preserves legacy special:minimized windows (ws_id <= 0) by placing them in their
    remembered workspace (falling back to default_minimized_workspace) so is_window_minimized
    windows never disappear from the taskbar.
    """
    filtered = filter_taskbar_clients(clients)
    buckets = {i: [] for i in range(1, max(1, int(workspace_count)) + 1)}
    remembered = remembered_workspaces or {}
    fallback_ws = max(1, int(default_minimized_workspace or 1))
    for c in filtered:
        ws = c.get("workspace") or {}
        ws_id = ws.get("id")
        ws_name = str(ws.get("name") or "")
        if not isinstance(ws_id, int) or ws_id <= 0:
            if ws_name == "special:minimized":
                addr = str(c.get("address") or "")
                target = remembered.get(addr)
                if not isinstance(target, int) or target <= 0:
                    raw_rem = c.get("remembered_workspace") or c.get("origin_workspace")
                    target = int(raw_rem) if isinstance(raw_rem, int) and raw_rem > 0 else fallback_ws
                ws_id = target
            else:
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


# Browser taskbar title cleanup (#449). A window counts as a browser when its class matches a
# known browser or its title ends with a known browser suffix.
BROWSER_CLASS_TOKENS = frozenset(
    {
        "brave",
        "chrome",
        "chromium",
        "firefox",
        "zen",
        "librewolf",
        "vivaldi",
        "edge",
        "opera",
        "floorp",
        "waterfox",
        "thorium",
        "mercury",
        "firedragon",
        "mullvad",
        "epiphany",
        "falkon",
        "midori",
        "qutebrowser",
    }
)
# Longest names first so "Google Chrome" wins over "Chrome".
BROWSER_SUFFIX_NAMES = (
    "Brave Browser",
    "Brave Origin",
    "Brave",
    "Google Chrome",
    "Chrome",
    "Chromium",
    "Mozilla Firefox",
    "Firefox Developer Edition",
    "Firefox Nightly",
    "Firefox",
    "Zen Browser",
    "Zen",
    "LibreWolf",
    "Vivaldi",
    "Microsoft Edge",
    "Edge",
    "Opera GX",
    "Opera",
    "Floorp",
    "Waterfox",
    "Thorium",
)
# Trailing " - Brave", " — Mozilla Firefox", " – Chromium", optionally with a profile or
# private-browsing note after the browser name (" - Google Chrome (Work)").
BROWSER_SUFFIX_RE = re.compile(
    r"\s+[-\u2010-\u2015\u2212]\s+(?:"
    + "|".join(re.escape(name) for name in BROWSER_SUFFIX_NAMES)
    + r")(?:\s+(?:Private Browsing|Incognito))?(?:\s+\([^()]*\))?\s*$",
    re.IGNORECASE,
)


def is_browser_class(app_class):
    """True when a Hyprland window class / app ID belongs to a known browser."""
    tokens = [t for t in re.split(r"[^a-z0-9]+", str(app_class or "").lower()) if t]
    return any(t in BROWSER_CLASS_TOKENS for t in tokens)


def format_taskbar_title(title, app_class=""):
    """Shorten a browser window title for its taskbar card (#449).

    Browser titles lose their trailing browser suffix and everything from the first ": "
    (colon followed by a space), so "https://example.com" and "localhost:8080" stay intact.
    Non-browser titles are returned unchanged. If cleanup would leave nothing, the title
    without its suffix (or the original title) is kept instead.
    """
    text = str(title or "").strip()
    if not text:
        return text
    stripped = BROWSER_SUFFIX_RE.sub("", text).strip()
    had_suffix = stripped != text
    if not had_suffix and not is_browser_class(app_class):
        return text
    base = stripped if stripped else text
    head = base.split(": ", 1)[0].strip()
    if head:
        return head
    return base


# Taskbar window card sizing (#387). Pixel chrome measured from the bar CSS:
# .demiarch-ws-group padding left/right + 2px start/end margins, inner spacing 4px,
# .demiarch-card padding 0 10px, 16px icon + 4px box spacing before the label.
# Workspace-pill chrome follows border_size (see taskbar_ws_pill_chrome); this is the
# shipped border_size 3 value (10 + 10 + 2 + 2) used when no cfg is given.
TASKBAR_WS_PILL_CHROME_PX = 24.0
TASKBAR_CARD_GAP_PX = 4.0
TASKBAR_EMPTY_WS_BUTTON_PX = 36.0
TASKBAR_CARD_PAD_PX = 20.0
TASKBAR_CARD_ICON_PX = 16.0
TASKBAR_CARD_ICON_GAP_PX = 4.0
TASKBAR_SIDE_GAP_PX = 12.0
# Smallest card kept clickable when crowded: icon + padding, or a short ellipsized label.
TASKBAR_CARD_MIN_OUTER_PX = 40.0
TASKBAR_CARD_MIN_LABEL_PX = 28.0
# Below this outer width a card with an icon drops its label (icon-only), as before.
TASKBAR_ICON_ONLY_OUTER_PX = 72.0
# Largest outer width of one taskbar card, even when the bar has room to spare (#449).
TASKBAR_CARD_MAX_OUTER_PX = 320.0
# Fallback side-pill widths before the left/right pills have a measurable size.
TASKBAR_FALLBACK_LEFT_PX = 80.0
TASKBAR_FALLBACK_RIGHT_PX = 600.0


def compute_taskbar_available_width(
    monitor_width,
    left_width=0.0,
    right_width=0.0,
    side_gap=TASKBAR_SIDE_GAP_PX,
):
    """Horizontal space the centred workspace/taskbar group may occupy without overlap.

    The group is centred on the monitor, so the wider of the bottom-left and bottom-right
    pills limits it on both sides; side_gap keeps breathing room next to each pill.
    """
    mon_w = float(monitor_width or 0) or 1920.0
    left = float(left_width or 0) or TASKBAR_FALLBACK_LEFT_PX
    right = float(right_width or 0) or TASKBAR_FALLBACK_RIGHT_PX
    side = max(0.0, left, right)
    return max(0.0, mon_w - 2.0 * (side + max(0.0, float(side_gap))))


def taskbar_ws_pill_chrome(cfg=None):
    """Chrome of one bottom-center workspace pill: left/right padding plus 2px start/end margins.

    The padding follows border_size (workspace_group_padding), so the chrome is 12px at
    border_size 0, 24px at 3 and 44px at 8 (outer ring on). Without cfg the shipped
    border_size 3 value TASKBAR_WS_PILL_CHROME_PX is returned.
    """
    if cfg is None:
        return TASKBAR_WS_PILL_CHROME_PX
    return 2.0 * float(workspace_group_padding(cfg)) + 4.0


def taskbar_chrome_width(
    workspace_card_counts, empty_button_width=TASKBAR_EMPTY_WS_BUTTON_PX, cfg=None
):
    """Width of workspace pill frames, gaps between cards and empty-workspace number buttons."""
    pill_chrome = taskbar_ws_pill_chrome(cfg)
    total = 0.0
    for n in workspace_card_counts or []:
        n = max(0, int(n))
        total += pill_chrome
        if n == 0:
            total += max(0.0, float(empty_button_width))
        else:
            total += (n - 1) * TASKBAR_CARD_GAP_PX
    return total


def distribute_taskbar_card_widths(
    natural_widths,
    available_for_cards,
    min_width=TASKBAR_CARD_MIN_OUTER_PX,
):
    """Fair outer-width budget per card (water-filling), never stretching past natural width.

    Cards keep their natural width while everything fits. When crowded, short cards keep
    their natural width and the remaining space is shared equally by the longer cards, so
    unused space from short titles goes to titles that need it. Budgets never drop below
    min_width, even when the floors together overflow the bar.
    """
    naturals = [max(0.0, float(w)) for w in (natural_widths or [])]
    n = len(naturals)
    if n == 0:
        return []
    avail = max(0.0, float(available_for_cards))
    floor = max(1.0, float(min_width))
    if sum(naturals) <= avail:
        return list(naturals)
    assigned = [0.0] * n
    remaining_space = avail
    remaining_count = n
    for i in sorted(range(n), key=lambda k: naturals[k]):
        share = remaining_space / remaining_count
        assigned[i] = min(naturals[i], max(0.0, share))
        remaining_space -= assigned[i]
        remaining_count -= 1
    # Keep the clickable floor even when the floors together overflow the bar.
    return [max(floor, a) for a in assigned]


def compute_taskbar_card_layout(
    cards_by_workspace,
    monitor_width,
    left_width=0.0,
    right_width=0.0,
    cfg=None,
):
    """Plan taskbar card widths from available bar space and the current cards.

    cards_by_workspace: list (one per workspace pill) of lists of (natural_outer_px, has_icon).
    Returns a list of the same shape of (outer_budget_px, icon_only) pairs. A card whose
    budget is below TASKBAR_ICON_ONLY_OUTER_PX and that has an icon becomes icon-only; the
    freed space is redistributed once to the remaining labelled cards.
    """
    groups = [list(g or []) for g in (cards_by_workspace or [])]
    counts = [len(g) for g in groups]
    flat = [c for g in groups for c in g]
    if not flat:
        return [[] for _ in groups]
    avail = compute_taskbar_available_width(monitor_width, left_width, right_width)
    chrome = taskbar_chrome_width(counts, cfg=cfg)
    for_cards = max(0.0, avail - chrome)
    # Cap each card's natural width so one long title cannot stretch across the bar (#449).
    naturals = [min(float(nat), TASKBAR_CARD_MAX_OUTER_PX) for nat, _icon in flat]
    budgets = distribute_taskbar_card_widths(naturals, for_cards)
    icon_only = [
        bool(icon) and b < TASKBAR_ICON_ONLY_OUTER_PX and b < nat - 0.5
        for (nat, icon), b in zip(flat, budgets)
    ]
    if any(icon_only):
        icon_outer = TASKBAR_CARD_PAD_PX + TASKBAR_CARD_ICON_PX
        labelled = [i for i, io in enumerate(icon_only) if not io]
        rest = for_cards - icon_outer * sum(1 for io in icon_only if io)
        redo = distribute_taskbar_card_widths([naturals[i] for i in labelled], max(0.0, rest))
        for i, b in zip(labelled, redo):
            budgets[i] = b
        for i, io in enumerate(icon_only):
            if io:
                budgets[i] = min(naturals[i], icon_outer)
    out = []
    k = 0
    for g in groups:
        row = []
        for _c in g:
            row.append((float(budgets[k]), bool(icon_only[k])))
            k += 1
        out.append(row)
    return out


def filter_clients_for_monitor(clients, monitor_name, hypr_monitors, active_monitor_count=1):
    """Filter Hyprland clients to those belonging to monitor_name when multiple bars are active."""
    if not clients:
        return []
    if active_monitor_count <= 1 or not monitor_name or not hypr_monitors:
        return list(clients)
    info = hypr_monitors.get(monitor_name)
    if not isinstance(info, dict):
        return list(clients)
    mon_id = info.get("id")
    if mon_id is None:
        return list(clients)
    if not any(isinstance(c.get("monitor"), int) for c in clients):
        return list(clients)
    return [c for c in clients if c.get("monitor") == mon_id]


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


# Active window title card sizing animation (#494). The bar's hover tooltips and the taskbar
# hover preview have no sizing animation, so the title card reuses the exponential easing of
# the taskbar card transitions (TaskbarCardAnim): each frame moves a fraction
# 1 - exp(-dt * speed) of the remaining distance, and retargets from the current width.
TITLE_PILL_ANIM_SPEED = 10.0
TITLE_PILL_ANIM_FRAME_MS = 16
TITLE_PILL_SNAP_PX = 0.5


class TitlePillWidthAnim:
    """Width animation state for the active window title card (#494)."""

    def __init__(self, speed=TITLE_PILL_ANIM_SPEED):
        self.speed = float(speed)
        self.current = 0.0
        self.target = 0.0
        self.running = False
        self.initialized = False

    def snap_to(self, width):
        """Jump to width without animating."""
        width = max(0.0, float(width))
        self.current = width
        self.target = width
        self.running = False
        self.initialized = True

    def set_target(self, width, animate=True):
        """Aim at width from the current width. Returns True while an animation should run."""
        width = max(0.0, float(width))
        if not self.initialized or not animate:
            self.snap_to(width)
            return False
        self.target = width
        if abs(self.current - self.target) <= TITLE_PILL_SNAP_PX:
            self.current = self.target
            self.running = False
            return False
        self.running = True
        return True

    def step(self, dt_sec):
        """Advance toward the target. Returns True while still animating."""
        if not self.running:
            return False
        t = 1.0 - math.exp(-max(0.0, float(dt_sec)) * self.speed)
        self.current += (self.target - self.current) * t
        if abs(self.current - self.target) <= TITLE_PILL_SNAP_PX:
            self.current = self.target
            self.running = False
        return self.running


def title_pill_animations_enabled(settings=None):
    """Whether GTK animations are enabled (gtk-enable-animations); True when unknown."""
    try:
        if settings is None:
            from gi.repository import Gtk

            settings = Gtk.Settings.get_default()
        if settings is None:
            return True
        return bool(settings.get_property("gtk-enable-animations"))
    except Exception:
        return True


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

    def has_active(self):
        return any(
            card.closing
            or card.display_x != card.target_x
            or card.width_factor != 1.0
            or card.opacity != 1.0
            for card in self.cards.values()
        )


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
            # Hyprland 0.57 Lua dispatchers (same form as startup.sh / minimize.sh).
            follow = "false" if self.silent else "true"
            return [[
                f'hl.dsp.window.move({{ window = "address:{self.address}", '
                f"workspace = {int(self.target_workspace)}, follow = {follow} }})"
            ]]
        if self.kind == "reorder" and self.swap_with:
            # Focus the dragged window first so the directional swap acts on it.
            return [
                [f'hl.dsp.focus({{ window = "address:{self.address}" }})'],
                [f'hl.dsp.window.swap({{ direction = "{self.swap_with}" }})'],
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
        self.hover_swap_address = None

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
        self.hover_swap_address = None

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
        self.hover_swap_address = None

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
                    self.hover_swap_address = addr
                    return
                if self.current_x > src_cx and self.current_x >= mid_x:
                    self.hover_swap_direction = "r"
                    self.hover_swap_address = addr
                    return

    def finish(
        self,
        existing_workspaces,
        silent=None,
        follow_mode=None,
        source_window_count=None,
        active_workspace=None,
    ):
        """Finish drag and return a DragAction describing the Hyprland operation."""
        if not self.active or not self.dragging or not self.address:
            self.cancel()
            return DragAction("none", None)
        if silent is not None:
            eff_silent = bool(silent)
        elif follow_mode is not None:
            count = 1 if source_window_count is None else int(source_window_count)
            eff_silent = not should_follow_dragged_window(
                follow_mode,
                self.source_workspace,
                count,
                active_workspace=active_workspace,
            )
        else:
            eff_silent = True
        addr = self.address
        action = DragAction("none", addr)
        if self.hover_new_workspace:
            next_ws = (max(existing_workspaces) + 1) if existing_workspaces else 1
            action = DragAction(
                "new_workspace", addr, target_workspace=next_ws, silent=eff_silent
            )
        elif self.hover_workspace is not None and self.hover_workspace != self.source_workspace:
            action = DragAction(
                "move_workspace", addr, target_workspace=self.hover_workspace, silent=eff_silent
            )
        elif self.hover_swap_direction in ("l", "r", "u", "d"):
            action = DragAction(
                "reorder", addr, swap_with=self.hover_swap_direction, silent=eff_silent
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
        self.hover_swap_address = None


def _point_in_rect(x, y, rect):
    rx, ry, rw, rh = rect
    return rx <= x <= (rx + rw) and ry <= y <= (ry + rh)


def clamp_held_card_position(x, y, card_w, card_h, bar_w, bar_h, pad_x=4.0, pad_y=2.0):
    """Clamp floating held card top-left (x, y) within bottom bar bounds."""
    cw = max(1.0, float(card_w))
    ch = max(1.0, float(card_h))
    bw = max(cw + 2.0 * float(pad_x), float(bar_w))
    bh = max(ch + 2.0 * float(pad_y), float(bar_h))
    min_x = float(pad_x)
    max_x = max(min_x, bw - cw - float(pad_x))
    min_y = float(pad_y)
    max_y = max(min_y, bh - ch - float(pad_y))
    return (
        max(min_x, min(max_x, float(x))),
        max(min_y, min(max_y, float(y))),
    )


class HeldCardDragAnimator:
    """Smooth damped floating held-card animation state for taskbar drag-and-drop."""

    FOLLOW_SPEED = 24.0
    SETTLE_SPEED = 20.0
    LIFT_SPEED = 18.0
    LIFT_OFFSET_Y = 3.0
    SETTLE_EPS_PX = 0.5
    LIFT_EPS = 0.02

    def __init__(self):
        self.reset()

    def reset(self):
        self.phase = "idle"
        self.address = None
        self.source_workspace = None
        self.label = ""
        self.icon_class = ""
        self.pixbuf = None
        self.active_window = False
        self.minimized = False
        self.urgent = False
        self.origin_rect = (0.0, 0.0, 0.0, 0.0)
        self.bar_width = 1920.0
        self.bar_height = float(BAR_HEIGHT)
        self.grab_offset_x = 0.0
        self.grab_offset_y = 0.0
        self.current_x = 0.0
        self.current_y = 0.0
        self.target_x = 0.0
        self.target_y = 0.0
        self.lift = 0.0
        self.opacity = 0.0
        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None
        self.insertion_x = None
        self.insertion_y = 0.0
        self.insertion_h = 0.0

    @property
    def is_active(self):
        return self.phase != "idle"

    def start_drag(
        self,
        address,
        source_workspace,
        origin_rect,
        pointer_x,
        pointer_y,
        bar_width,
        bar_height,
        label="",
        icon_class="",
        pixbuf=None,
        active_window=False,
        minimized=False,
        urgent=False,
        press_x=None,
        press_y=None,
    ):
        """Activate lifted floating held-card tracking once drag threshold is crossed."""
        ox, oy, ow, oh = (float(v) for v in origin_rect)
        self.phase = "dragging"
        self.address = str(address)
        self.source_workspace = int(source_workspace)
        self.origin_rect = (ox, oy, max(24.0, ow), max(18.0, oh))
        self.bar_width = max(1.0, float(bar_width))
        self.bar_height = max(1.0, float(bar_height))
        self.label = str(label or "")
        self.icon_class = str(icon_class or "")
        self.pixbuf = pixbuf
        self.active_window = bool(active_window)
        self.minimized = bool(minimized)
        self.urgent = bool(urgent)

        anchor_x = float(press_x) if press_x is not None else float(pointer_x)
        anchor_y = float(press_y) if press_y is not None else float(pointer_y)
        self.grab_offset_x = max(0.0, min(self.origin_rect[2], anchor_x - ox))
        self.grab_offset_y = max(0.0, min(self.origin_rect[3], anchor_y - oy))

        self.current_x = ox
        self.current_y = oy
        self.lift = 0.0
        self.opacity = 1.0
        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None
        self.insertion_x = None
        self.update_pointer(pointer_x, pointer_y)

    def update_pointer(
        self,
        pointer_x,
        pointer_y,
        hover_workspace=None,
        hover_new_workspace=False,
        hover_swap_direction=None,
        insertion_rect=None,
    ):
        """Update target position and drop-target feedback while dragging."""
        if self.phase != "dragging":
            return
        _ox, oy, cw, ch = self.origin_rect
        raw_x = float(pointer_x) - self.grab_offset_x
        raw_y = oy - self.LIFT_OFFSET_Y + (float(pointer_y) - (oy + self.grab_offset_y)) * 0.25
        self.target_x, self.target_y = clamp_held_card_position(
            raw_x, raw_y, cw, ch, self.bar_width, self.bar_height
        )
        self.hover_workspace = hover_workspace
        self.hover_new_workspace = bool(hover_new_workspace)
        self.hover_swap_direction = hover_swap_direction
        if hover_swap_direction in ("l", "r") and insertion_rect is not None:
            ix, iy, iw, ih = (float(v) for v in insertion_rect)
            self.insertion_x = ix if hover_swap_direction == "l" else (ix + iw)
            self.insertion_y = iy
            self.insertion_h = ih
        else:
            self.insertion_x = None

    def begin_settle(self, target_rect=None):
        """Smoothly settle the held card into target_rect on a valid drop."""
        if self.phase == "idle":
            return
        self.phase = "settling"
        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None
        self.insertion_x = None
        _ox, oy, cw, ch = self.origin_rect
        if target_rect is not None:
            tx, ty, tw, th = (float(v) for v in target_rect)
            dest_x = tx + (tw - cw) / 2.0
            dest_y = ty + (th - ch) / 2.0
            self.target_x, self.target_y = clamp_held_card_position(
                dest_x, dest_y, cw, ch, self.bar_width, self.bar_height
            )
        else:
            self.target_x, self.target_y = clamp_held_card_position(
                self.current_x, oy, cw, ch, self.bar_width, self.bar_height
            )

    def begin_cancel(self):
        """Smoothly spring the held card back to its origin slot on cancel or invalid drop."""
        if self.phase == "idle":
            return
        self.phase = "canceling"
        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None
        self.insertion_x = None
        ox, oy, cw, ch = self.origin_rect
        self.target_x, self.target_y = clamp_held_card_position(
            ox, oy, cw, ch, self.bar_width, self.bar_height
        )

    def step(self, dt_sec):
        """Advance smooth damped interpolation by dt_sec. Returns True while still active."""
        if self.phase == "idle":
            return False
        dt = max(0.0, min(0.1, float(dt_sec)))
        pos_speed = self.FOLLOW_SPEED if self.phase == "dragging" else self.SETTLE_SPEED
        t_pos = 1.0 - math.exp(-dt * pos_speed)
        t_lift = 1.0 - math.exp(-dt * self.LIFT_SPEED)
        target_lift = 1.0 if self.phase == "dragging" else 0.0

        self.current_x += (self.target_x - self.current_x) * t_pos
        self.current_y += (self.target_y - self.current_y) * t_pos
        self.lift += (target_lift - self.lift) * t_lift

        if self.phase in ("settling", "canceling"):
            dist = math.hypot(self.target_x - self.current_x, self.target_y - self.current_y)
            if self.phase == "settling":
                self.opacity = max(0.0, min(1.0, self.lift * 1.4 + 0.15))
            if dist <= self.SETTLE_EPS_PX and self.lift <= self.LIFT_EPS:
                self.reset()
                return False
        return True

    def current_rect(self):
        """Return current floating card rect (x, y, w, h)."""
        return (self.current_x, self.current_y, self.origin_rect[2], self.origin_rect[3])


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
        # Bumped by every event that changes which workspace or monitor is shown, so a
        # snapshot fetched before such an event can be told apart (#564).
        self.view_seq = 0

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
        if event in (
            "workspace",
            "workspacev2",
            "focusedmon",
            "focusedmonv2",
            "monitoradded",
            "monitoraddedv2",
            "monitorremoved",
            "monitorremovedv2",
        ):
            self.view_seq += 1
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
            "fullscreen",
            "fullscreenv2",
            "minimized",
            "changetags",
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
        elif event == "configreloaded":
            dirty.add("config")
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


def workspace_focus_expr(ws_id):
    """Hyprland 0.57 Lua dispatcher that focuses workspace ws_id (matches binds.lua)."""
    return f"hl.dsp.focus({{ workspace = {int(ws_id)} }})"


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


def updates_click_cmd(bar_edge="bottom", cfg_home=None):
    """Build the updates.sh left-click command anchored to the tray corner for bar_edge."""
    anchor = "northeast" if str(bar_edge).strip().lower() == "top" else "southeast"
    base = cfg_home if cfg_home is not None else config_home()
    return [os.path.join(base, "waybar", "updates.sh"), "update", "--anchor", anchor]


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
                if len(parts) == 3 and parts[1].startswith("connected"):
                    if parts[0] == "wifi":
                        return {"text": f"󰤨 {parts[2]}", "state": "wifi", "name": parts[2]}
                    if parts[0] == "ethernet":
                        return {"text": "󰈀 Wired", "state": "ethernet", "name": parts[2]}
    except (OSError, subprocess.SubprocessError):
        pass
    return {"text": "󰖪 Offline", "state": "disconnected", "name": ""}


def _stop_bluetoothctl_group(proc, grace=1.0):
    """Stop a timed-out bluetoothctl and anything it started, then reap it."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            break
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            proc.poll()
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                break
            except PermissionError:
                break
            time.sleep(0.02)
        else:
            continue
        break
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass


def _run_bluetoothctl(args, timeout=1.5):
    """Run bluetoothctl in its own session with stdin closed, and kill the group on timeout."""
    proc = subprocess.Popen(
        ["bluetoothctl", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop_bluetoothctl_group(proc)
        try:
            proc.communicate(timeout=1.0)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


def read_bluetooth_status():
    try:
        proc = _run_bluetoothctl(["show"])
        if proc.returncode == 0:
            if "Powered: no" in proc.stdout:
                return {"text": "󰂲 Off", "powered": False}
            devs = _run_bluetoothctl(["devices", "Connected"])
            if devs.returncode == 0 and devs.stdout.strip():
                first = devs.stdout.strip().splitlines()[0].split(" ", 2)
                alias = first[2] if len(first) > 2 else "Connected"
                return {"text": f"󰂱 {alias}", "powered": True, "connected": alias}
            return {"text": "󰂯 On", "powered": True, "connected": ""}
    except (OSError, subprocess.SubprocessError):
        pass
    return {"text": "󰂲 Off", "powered": False}


def _sanitized_spawn_env(env=None):
    """Copy env for a process the bar starts, without the bar's gtk-layer-shell preload.

    bar.sh starts the bar with LD_PRELOAD=libgtk-layer-shell, and every child inherits it,
    so rofi, the menu scripts and their helpers all load GTK3 through it. Menus opened from
    a bar click do not need it: the GTK panels load gtk-layer-shell themselves with ctypes.
    Unrelated LD_PRELOAD entries are kept, and LD_PRELOAD is dropped when none remain.
    """
    clean = dict(os.environ if env is None else env)
    preload = clean.get("LD_PRELOAD")
    if not preload:
        return clean
    kept = [
        entry
        for entry in preload.replace(" ", ":").split(":")
        if entry and not os.path.basename(entry).startswith("libgtk-layer-shell.so")
    ]
    if kept:
        clean["LD_PRELOAD"] = ":".join(kept)
    else:
        clean.pop("LD_PRELOAD", None)
    return clean


def bar_pill_screen_origin(edge, monitor_geom, bar_window_height):
    """Screen (x, y) of a bar window's top-left corner.

    monitor_geom is the monitor's logical geometry (x, y, width, height). The top bar starts
    at the monitor's top edge; the bottom bar ends at the monitor's bottom edge.
    """
    mx, my, _mw, mh = (int(v) for v in monitor_geom)
    if edge == "top":
        return mx, my
    return mx, my + mh - int(bar_window_height)


def _popup_debug_log(message, **fields):
    """Append a timestamped debug line to $XDG_RUNTIME_DIR/demiarch-popup.log when enabled."""
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/demiarch-runtime-{os.getuid()}"
    if os.environ.get("DEMIARCH_POPUP_DEBUG") != "1" and not os.path.exists(
        os.path.join(rt, "demiarch-popup-debug")
    ):
        return
    try:
        now = time.time()
        lt = time.localtime(now)
        ms = int((now - int(now)) * 1000)
        ts = f"{time.strftime('%Y-%m-%d %H:%M:%S', lt)}.{ms:03d}"
        extras = " ".join(f"{k}={v!r}" for k, v in fields.items())
        line = f"{ts} pid={os.getpid()} [bar-click] {message}"
        if extras:
            line += " " + extras
        with open(os.path.join(rt, "demiarch-popup.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _spawn_bar_panel(button, cmd):
    """Log a bar popup button click (when debug is enabled) and spawn the launcher."""
    existing = None
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/demiarch-runtime-{os.getuid()}"
    if os.environ.get("DEMIARCH_POPUP_DEBUG") == "1" or os.path.exists(
        os.path.join(rt, "demiarch-popup-debug")
    ):
        try:
            with open(
                os.path.join(rt, f"demiarch-bar-panel.{os.getuid()}"), encoding="utf-8"
            ) as fh:
                existing = fh.read().strip()
        except OSError:
            existing = None
        _popup_debug_log("received_click", button=button, existing_pid=existing, cmd=cmd)
    _spawn_detached(cmd)


def _spawn_detached(cmd):
    if os.environ.get("DEMIARCH_PANEL_TIMING") == "1":
        try:
            rt = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/demiarch-runtime-{os.getuid()}"
            now = time.time()
            lt = time.localtime(now)
            ms = int((now - int(now)) * 1000)
            ts = f"{time.strftime('%Y-%m-%d %H:%M:%S', lt)}.{ms:03d}"
            mono_ms = round(time.monotonic() * 1000.0, 2)
            label = os.path.basename(cmd[0]) if cmd else "unknown"
            with open(os.path.join(rt, "demiarch-popup.log"), "a", encoding="utf-8") as fh:
                fh.write(f"{ts} pid={os.getpid()} [timing] panel={label!r} stage='click' t_mono_ms={mono_ms:.2f} cmd={cmd!r}\n")
        except OSError:
            pass
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
            env=_sanitized_spawn_env(),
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


def _coerce_for_type(raw_value, existing, key):
    """Coerce raw_value based on the target config field's expected type."""
    if isinstance(existing, bool):
        if isinstance(raw_value, bool):
            return raw_value
        low = str(raw_value).strip().lower()
        if low in ("true", "on", "yes", "1"):
            return True
        if low in ("false", "off", "no", "0"):
            return False
        raise ValueError(f"{key} expects a boolean (true/false/on/off)")
    if isinstance(existing, int):
        if isinstance(raw_value, bool):
            raise ValueError(f"{key} expects an integer")
        if isinstance(raw_value, int):
            return raw_value
        text = str(raw_value).strip()
        try:
            return int(text)
        except ValueError as exc:
            raise ValueError(f"{key} expects an integer") from exc
    if isinstance(existing, float):
        if isinstance(raw_value, bool):
            raise ValueError(f"{key} expects a number")
        if isinstance(raw_value, (int, float)):
            return float(raw_value)
        text = str(raw_value).strip()
        try:
            return float(text)
        except ValueError as exc:
            raise ValueError(f"{key} expects a number") from exc
    return str(raw_value)


def set_config_key(cfg, key, raw_value):
    """Set a top-level or dotted config key (e.g. 'auto_hide', 'bar_height')."""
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
    if str(key) == "follow_dragged_window":
        cur[leaf] = normalize_follow_dragged_window(raw_value)
    elif str(key) == "popup_dim_opacity":
        value = _coerce_for_type(raw_value, existing, key)
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError("popup_dim_opacity expects a number from 0 to 1")
        cur[leaf] = value
    else:
        cur[leaf] = _coerce_for_type(raw_value, existing, key)
    return validate_config(updated)


def get_config_key(cfg, key):
    cur = cfg
    for p in [x for x in str(key).split(".") if x]:
        if not isinstance(cur, dict) or p not in cur:
            raise KeyError(f"unknown config key: {key}")
        cur = cur[p]
    return cur


def collect_status():
    cfg = load_config(resolve_hyprland=True)
    pid = find_running_pid()
    hidden = os.path.exists(hidden_state_path()) or os.path.exists(hide_file_path())
    palette = load_palette()
    geom = read_geometry_registry()
    last = read_last_action()
    return {
        "running": pid is not None,
        "pid": pid,
        "visible": (not hidden) and bool(cfg["visible"]),
        "bar_height": effective_bar_height(cfg),
        "workspace_count": load_workspace_count(),
        "auto_hide": cfg["auto_hide"],
        "spatial_taskbar_order": cfg["spatial_taskbar_order"],
        "chrome_dnd": cfg["chrome_dnd"],
        "follow_dragged_window": cfg["follow_dragged_window"],
        "hover_previews": cfg["hover_previews"],
        "config_path": bar_config_path(),
        "palette_path": colors_css_path(),
        "palette_primary": palette.get("primary", DEFAULT_PALETTE["primary"]),
        "tracked_windows": len(geom.get("windows") or {}),
        "last_action": last,
    }


# ────────────────────────────────────────── Runtime Helpers (Testable Headless) ──


SWAYNC_ICONS = {
    "notification": "󰂚",
    "none": "󰂜",
    "dnd-notification": "󰂛",
    "dnd-none": "󰂛",
    "inhibited-notification": "󰂚",
    "inhibited-none": "󰂜",
    "dnd-inhibited-notification": "󰂛",
    "dnd-inhibited-none": "󰂛",
}


# ───────────────────────────────────────────── swaync-client watcher cleanup ──
# The notification watcher ('swaync-client -swb') is a long-lived child. Without cleanup it
# outlived bar restarts as an orphan (PPID 1), so it is stopped on exit and asks the kernel
# to SIGTERM it if the bar dies for any reason, SIGKILL and crashes included.

PR_SET_PDEATHSIG = 1
_SWAYNC_STOP = threading.Event()
_SWAYNC_PROCS = set()
_SWAYNC_LOCK = threading.Lock()
_LIBC = None


def _linux_libc():
    global _LIBC
    if _LIBC is None and sys.platform.startswith("linux"):
        try:
            _LIBC = ctypes.CDLL(None, use_errno=True)
        except OSError:
            _LIBC = False
    return _LIBC or None


def child_die_with_parent(parent_pid=None):
    """preexec_fn: ask the kernel to SIGTERM this child when its parent thread dies.

    Runs in the child between fork and exec and only calls prctl and getppid through a
    libc loaded before the fork, so it does not depend on locks other threads may hold.
    """
    libc = _linux_libc()
    parent_pid = os.getpid() if parent_pid is None else parent_pid

    def preexec():
        if libc is not None:
            libc.prctl(PR_SET_PDEATHSIG, int(signal.SIGTERM))
        # The parent may already have died between fork and prctl.
        getppid = libc.getppid if libc is not None else os.getppid
        if getppid() != parent_pid:
            os._exit(0)

    return preexec


def _hyprland_session_alive():
    """Whether the Hyprland session that started the bar is still there."""
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not sig or not runtime:
        return True
    base = os.path.join(runtime, "hypr", sig)
    return os.path.exists(os.path.join(base, ".socket2.sock")) or os.path.exists(
        os.path.join(base, ".socket.sock"))


def spawn_swaync_watcher(popen=subprocess.Popen):
    """Start 'swaync-client -swb' tied to this bar process."""
    proc = popen(
        ["swaync-client", "-swb"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        preexec_fn=child_die_with_parent(),
    )
    with _SWAYNC_LOCK:
        _SWAYNC_PROCS.add(proc)
    return proc


def _forget_swaync_watcher(proc):
    if proc is None:
        return
    with _SWAYNC_LOCK:
        _SWAYNC_PROCS.discard(proc)


def stop_child_process(proc, timeout=1.0):
    """Terminate and reap a child process; kill it if it ignores SIGTERM."""
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass


def stop_swaync_watchers():
    """Stop the notification watcher and keep it from being restarted."""
    _SWAYNC_STOP.set()
    with _SWAYNC_LOCK:
        procs = list(_SWAYNC_PROCS)
    for proc in procs:
        stop_child_process(proc)
        _forget_swaync_watcher(proc)


atexit.register(stop_swaync_watchers)
_linux_libc()


def parse_swaync_line(line):
    """Parse one JSON line from 'swaync-client -swb' into bar notification state."""
    raw = (line or "").strip()
    if not raw:
        return {
            "icon": SWAYNC_ICONS["none"],
            "label": SWAYNC_ICONS["none"],
            "count": 0,
            "dnd": False,
            "tooltip": "Notifications",
            "css_class": "none",
        }
    try:
        data = json.loads(raw)
    except ValueError:
        return {
            "icon": SWAYNC_ICONS["none"],
            "label": SWAYNC_ICONS["none"],
            "count": 0,
            "dnd": False,
            "tooltip": "Notifications",
            "css_class": "none",
        }
    alt = str(data.get("alt") or "none").strip()
    text_val = str(data.get("text") or "").strip()
    try:
        count = max(0, int(text_val)) if text_val else 0
    except ValueError:
        count = 0
    dnd = "dnd" in alt or "dnd" in str(data.get("class") or "")
    icon = SWAYNC_ICONS.get(alt, SWAYNC_ICONS["dnd-none" if dnd else "none"])
    label = f"{icon} {count}" if count > 0 else icon
    tooltip = str(data.get("tooltip") or (f"{count} unread notifications" if count else "No notifications"))
    css_class = str(data.get("class") or alt or "none")
    return {
        "icon": icon,
        "label": label,
        "count": count,
        "dnd": dnd,
        "tooltip": tooltip,
        "css_class": css_class,
    }


def parse_sni_item_id(raw_id, sender=None):
    """Parse an SNI registration string into (bus_name, object_path)."""
    text = str(raw_id or "").strip()
    if not text:
        return (None, None)
    if text.startswith("/"):
        return (str(sender).strip() if sender else None, text)
    if "/" in text:
        service, path = text.split("/", 1)
        return (service.strip(), "/" + path.lstrip("/"))
    return (text, "/StatusNotifierItem")


def sni_pixmap_to_rgba(width, height, argb_bytes):
    """Convert StatusNotifierItem IconPixmap network-order ARGB32 bytes to RGBA."""
    w, h = int(width), int(height)
    expected = w * h * 4
    if w <= 0 or h <= 0 or len(argb_bytes) < expected:
        return b""
    out = bytearray(expected)
    for i in range(0, expected, 4):
        a = argb_bytes[i]
        r = argb_bytes[i + 1]
        g = argb_bytes[i + 2]
        b = argb_bytes[i + 3]
        out[i] = r
        out[i + 1] = g
        out[i + 2] = b
        out[i + 3] = a
    return bytes(out)



SNI_TRAY_CACHE_NAME = "sni-tray-items.json"
SNI_TRAY_CACHE_MAX_ENTRIES = 128
SNI_TRAY_CACHE_MAX_BYTES = 64 * 1024
SNI_ITEM_NAME_PREFIX = "org.kde.StatusNotifierItem-"
_SNI_BUS_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,255}$")
_SNI_OBJECT_PATH_RE = re.compile(r"^/(?:[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*)?$")


def sni_tray_cache_path():
    """Runtime cache of live tray (bus_name, object_path) pairs (#544)."""
    dg = _import_demiarch_gtk()
    try:
        base = dg.secure_runtime_dir() if dg is not None else runtime_dir()
    except Exception:
        base = runtime_dir()
    return os.path.join(base, "demiarch", SNI_TRAY_CACHE_NAME)


def _sni_cache_dir_ok(directory, create=False):
    if create:
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            pass
        except OSError:
            return False
    try:
        st = os.lstat(directory)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    if st.st_uid != os.getuid() or (st.st_mode & 0o002):
        return False
    return True


def valid_sni_cache_pair(bus_name, object_path):
    if not isinstance(bus_name, str) or not isinstance(object_path, str):
        return False
    if not bus_name or not _SNI_BUS_NAME_RE.match(bus_name):
        return False
    if not object_path.startswith("/") or len(object_path) > 255:
        return False
    return bool(_SNI_OBJECT_PATH_RE.match(object_path))


def normalize_sni_cache_entries(data):
    if isinstance(data, dict):
        data = data.get("items")
    if not isinstance(data, list):
        return []
    out = []
    seen = set()
    for entry in data:
        if isinstance(entry, dict):
            bus_name = entry.get("bus_name")
            object_path = entry.get("object_path")
        elif isinstance(entry, (list, tuple)) and len(entry) == 2:
            bus_name, object_path = entry
        else:
            continue
        if not valid_sni_cache_pair(bus_name, object_path):
            continue
        pair = (bus_name, object_path)
        if pair in seen:
            continue
        seen.add(pair)
        out.append(pair)
        if len(out) >= SNI_TRAY_CACHE_MAX_ENTRIES:
            break
    return out


def load_sni_tray_cache(path=None):
    """Load cached tray pairs. Refuses symlinks, non-regular files, and bad JSON."""
    path = path or sni_tray_cache_path()
    directory = os.path.dirname(path)
    if not _sni_cache_dir_ok(directory, create=False):
        return []
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            return []
        if st.st_size > SNI_TRAY_CACHE_MAX_BYTES:
            return []
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = None
            raw = fh.read(SNI_TRAY_CACHE_MAX_BYTES + 1)
    except (OSError, UnicodeError):
        return []
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    if len(raw) > SNI_TRAY_CACHE_MAX_BYTES:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return normalize_sni_cache_entries(data)


def save_sni_tray_cache(entries, path=None):
    """Atomically write tray pairs with mode 0600. Never raises."""
    path = path or sni_tray_cache_path()
    directory = os.path.dirname(path)
    if not _sni_cache_dir_ok(directory, create=True):
        return False
    pairs = normalize_sni_cache_entries(list(entries))
    payload = json.dumps({"items": [[bus, obj] for bus, obj in pairs]}, separators=(",", ":"))
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".sni-tray-items.", suffix=".tmp", dir=directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.replace(tmp, path)
        tmp = None
        return True
    except OSError as exc:
        print(f"demiarch-bar: could not write tray cache: {exc}", file=sys.stderr, flush=True)
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


class SniWatcherState:
    """Pure state tracker for org.kde.StatusNotifierWatcher items and hosts."""

    def __init__(self):
        self.items = {}
        self.hosts = set()

    def register_item(self, raw_id, sender=None):
        service, path = parse_sni_item_id(raw_id, sender=sender)
        if not service or not path:
            return None
        key = f"{service}{path}"
        if key in self.items:
            return None
        self.items[key] = {"key": key, "service": service, "path": path, "sender": sender or service}
        return self.items[key]

    def unregister_item(self, key):
        return self.items.pop(key, None)

    def remove_by_owner(self, owner):
        removed = []
        for key, info in list(self.items.items()):
            if info.get("service") == owner or info.get("sender") == owner:
                removed.append(self.items.pop(key))
        self.hosts.discard(owner)
        return removed

    def register_host(self, host_service):
        if host_service:
            self.hosts.add(str(host_service))

    @property
    def registered_item_ids(self):
        return list(self.items.keys())


def compute_bar_visibility(hidden, cfg):
    """Return (top_visible, bottom_visible) respecting hidden state and show_top/show_bottom."""
    if hidden:
        return (False, False)
    return (bool(cfg.get("show_top", True)), bool(cfg.get("show_bottom", True)))


def compute_pill_draw_rect(
    alloc_w,
    alloc_h,
    visible_edges,
    border_w,
    outer_ring=True,
    outer_ring_size=None,
):
    """Compute inset pill (x, y, w, h) inside [0, alloc_w] x [0, alloc_h] so borders never clip.

    The gradient border stroke is centred on the pill path and the outer ring sits just
    outside it, so each visible edge reserves outer_ring_size + border_w / 2 (3 + 1.5 = 4.5px
    by default, covering the full 3px ring plus the outer half of the 3px border).
    outer_ring_size defaults to the border width, matching borders-plus-plus.
    """
    border_w = max(0.0, float(border_w))
    if outer_ring_size is None:
        outer_ring_size = border_w
    inset = (max(0.0, float(outer_ring_size)) if outer_ring else 0.0) + (border_w / 2.0)
    ve = visible_edges or {}
    inset_l = inset if ve.get("left", True) else 0.0
    inset_r = inset if ve.get("right", True) else 0.0
    inset_t = inset if ve.get("top", True) else 0.0
    inset_b = inset if ve.get("bottom", True) else 0.0
    pw = max(2.0, float(alloc_w) - inset_l - inset_r)
    ph = max(2.0, float(alloc_h) - inset_t - inset_b)
    return (inset_l, inset_t, pw, ph)


def compute_pill_base_margins(
    edge,
    slot,
    edge_flush=True,
    border_w=BORDER_SIZE,
    outer_ring=True,
    outer_ring_size=None,
):
    """Compute inward-facing base margins for PillFrame.inner so children clear border + ring.

    On bottom/center, returns zeros because each WorkspacePill renders its own frame and must
    sit flush on the bottom screen edge.
    """
    if edge == "bottom" and slot == "center":
        return {"start": 0, "end": 0, "top": 0, "bottom": 0}
    edges = pill_visible_edges(edge, slot, edge_flush=edge_flush)
    bw = max(0.0, float(border_w))
    rw = max(0.0, float(bw if outer_ring_size is None else outer_ring_size)) if outer_ring else 0.0
    # 4px dark gap between inner cards and the 6px pill frame (or screen edge), matching Waybar.
    bordered_pad = int(math.ceil(bw + rw)) + 4
    flush_pad = 4
    return {
        "start": bordered_pad if edges.get("left", True) else flush_pad,
        "end": bordered_pad if edges.get("right", True) else flush_pad,
        "top": bordered_pad if edges.get("top", True) else flush_pad,
        "bottom": bordered_pad if edges.get("bottom", True) else flush_pad,
    }


def workspace_group_padding(cfg):
    """Top/left/right CSS padding for a bottom-center workspace pill under cfg.

    Matches the bordered edge-pill content margin: ceil(border + outer ring) + 4px dark gap.
    The bottom stays a 4px gap because workspace pills sit flush on the bottom screen edge.
    """
    cfg = cfg or {}
    bw = max(0.0, float(cfg.get("border_size", BORDER_SIZE)))
    rw = outer_ring_width(cfg) if bool(cfg.get("outer_border_ring", True)) else 0.0
    return int(math.ceil(bw + rw)) + 4


def pill_content_margins(edge, slot, cfg):
    """Inner content margins for an edge pill under cfg's border_size and outer ring."""
    cfg = cfg or {}
    return compute_pill_base_margins(
        edge,
        slot,
        edge_flush=bool(cfg.get("edge_flush", True)),
        border_w=cfg.get("border_size", BORDER_SIZE),
        outer_ring=bool(cfg.get("outer_border_ring", True)),
        outer_ring_size=outer_ring_width(cfg),
    )


def min_bar_height(position, cfg=None):
    """Smallest height the content of the top or bottom bar can draw (#620).

    Buttons and cards are at least BAR_BUTTON_MIN_HEIGHT_PX tall, and the pill content margins
    (or the bottom-center workspace pill padding) sit above and below them. Inactive bottom
    workspace pills also keep ACTIVE_WORKSPACE_LIFT_PX of headroom above them.
    """
    cfg = cfg or {}
    if position == "bottom":
        side = pill_content_margins("bottom", "left", cfg)
        vertical = max(side["top"] + side["bottom"], workspace_group_padding(cfg) + 4)
        return BAR_BUTTON_MIN_HEIGHT_PX + vertical + ACTIVE_WORKSPACE_LIFT_PX
    side = pill_content_margins("top", "center", cfg)
    return BAR_BUTTON_MIN_HEIGHT_PX + side["top"] + side["bottom"]


def bar_height_floor(cfg=None):
    """Smallest bar_height both bars can draw; one setting controls both."""
    return max(min_bar_height("top", cfg), min_bar_height("bottom", cfg))


def effective_bar_height(cfg):
    """The height the bars actually draw: the configured height, raised to the content floor."""
    cfg = cfg or {}
    return max(int(cfg.get("bar_height", BAR_HEIGHT)), bar_height_floor(cfg))


def apply_pill_content_margins(pill, cfg):
    """Re-apply inner content margins to an existing edge pill after a config reload."""
    inner = getattr(pill, "inner", None)
    if inner is None:
        return None
    base = pill_content_margins(pill.edge, pill.slot, cfg)
    inner.set_margin_start(base["start"])
    inner.set_margin_end(base["end"])
    inner.set_margin_top(base["top"])
    inner.set_margin_bottom(base["bottom"])
    return base


def resolve_monitor_name(monitor, hypr_monitors, focused_monitor=""):
    """Match a GdkMonitor to its Hyprland monitor name, handling fractional/scaled outputs."""
    mons = hypr_monitors or {}
    if monitor is None:
        return focused_monitor or next(iter(mons), "")

    if hasattr(monitor, "get_connector"):
        try:
            cname = monitor.get_connector() or ""
        except Exception:
            cname = ""
        if cname and cname in mons:
            return cname

    geo = None
    if hasattr(monitor, "get_geometry"):
        try:
            geo = monitor.get_geometry()
        except Exception:
            geo = None
    if geo is not None and mons:
        best_name = ""
        best_score = None
        for name, info in mons.items():
            if not isinstance(info, dict):
                continue
            hx = int(info.get("x", 0))
            hy = int(info.get("y", 0))
            scale = float(info.get("scale") or 1.0)
            if scale <= 0.0:
                scale = 1.0
            hw = float(info.get("width") or 0)
            hh = float(info.get("height") or 0)
            transform = int(info.get("transform") or 0)
            if transform in (1, 3, 5, 7):
                hw, hh = hh, hw
            lw = int(round(hw / scale)) if hw > 0 else 0
            lh = int(round(hh / scale)) if hh > 0 else 0

            dx = abs(hx - int(geo.x))
            dy = abs(hy - int(geo.y))
            pos_exact = dx <= 2 and dy <= 2
            size_match = lw > 0 and abs(lw - int(geo.width)) <= 4 and abs(lh - int(geo.height)) <= 4
            if pos_exact and size_match:
                return name
            if pos_exact:
                score = (0, dx + dy)
            elif size_match:
                score = (1, dx + dy)
            else:
                continue
            if best_score is None or score < best_score:
                best_score = score
                best_name = name
        if best_name:
            return best_name

    model = ""
    if hasattr(monitor, "get_model"):
        try:
            model = (monitor.get_model() or "").strip()
        except Exception:
            model = ""
    if model:
        if model in mons:
            return model
        for name, info in mons.items():
            if not isinstance(info, dict):
                continue
            if model == (info.get("model") or "").strip() or model == (info.get("description") or "").strip():
                return name

    return focused_monitor or next(iter(mons), "")



SCREENSAVER_CLASSES = frozenset({"org.demiarch.screensaver", "demiarch-screensaver"})


def hover_preview_should_hide(preview_address, clients):
    """True when a taskbar hover preview should be dismissed (#592).

    GTK does not send leave-notify when the hovered card is removed, so closing the
    previewed window leaves the overlay preview on screen. The preview is an overlay
    layer surface, so it also stays visible above the fullscreen screensaver.
    Hide it when the previewed window is gone, or when a screensaver window is open.
    """
    if not preview_address:
        return False
    found = False
    for client in clients or []:
        cls = str(client.get("class") or client.get("initialClass") or "")
        if cls in SCREENSAVER_CLASSES:
            return True
        if str(client.get("address") or "") == str(preview_address):
            found = True
    return not found


def compute_preview_position(card_local_x, card_w, preview_w, monitor_w, bar_height, gap=8):
    """Compute (margin_left, margin_bottom) for a Wayland overlay hover preview."""
    mon_w = max(1, int(monitor_w or 1920))
    pw = max(1, int(preview_w or 200))
    raw_left = int(round(float(card_local_x) + (float(card_w) - float(pw)) / 2.0))
    margin_left = max(4, min(max(4, mon_w - pw - 4), raw_left))
    margin_bottom = max(0, int(bar_height)) + max(0, int(gap))
    return (margin_left, margin_bottom)


# Widest text line in the hover preview title (#472). Matches the widest taskbar card, so a
# long title wraps onto more lines instead of being cut off shorter than the card.
PREVIEW_TITLE_MAX_WIDTH_PX = int(TASKBAR_CARD_MAX_OUTER_PX)
# Gap kept between the hover preview and the left/right monitor edges.
PREVIEW_EDGE_MARGIN_PX = 4
# .demiarch-preview-box horizontal padding (12px each side) plus the 1px window border.
PREVIEW_BOX_CHROME_PX = 26


def preview_title_width_cap(monitor_w, max_px=PREVIEW_TITLE_MAX_WIDTH_PX):
    """Widest hover preview title line in pixels, kept inside the monitor (#472)."""
    mon_w = max(1, int(monitor_w or 1920))
    room = mon_w - 2 * PREVIEW_EDGE_MARGIN_PX - PREVIEW_BOX_CHROME_PX
    return max(1, min(int(max_px), room))


def fit_preview_title_label(label, title, max_width_px):
    """Show the full hover preview title, wrapping long titles within max_width_px (#472).

    Returns the title line width the label asks for, in pixels.
    """
    from gi.repository import Pango

    cap = max(1, int(max_width_px))
    label.set_ellipsize(Pango.EllipsizeMode.NONE)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_text(title)
    natural = label.create_pango_layout(title).get_pixel_extents()[1].width
    zero = label.create_pango_layout("0").get_pixel_extents()[1].width or 1
    # max-width-chars counts digit widths and caps the natural width, so the popup's preferred
    # width (used to place it) matches the wrapped width. The pixel request keeps titles that
    # fit on one line from wrapping at the label's narrower minimum width.
    label.set_max_width_chars(max(1, cap // zero))
    label.set_size_request(max(1, min(int(natural), cap)), -1)
    return max(1, min(int(natural), cap))


def clamp_preview_origin(
    card_x,
    card_y,
    card_w,
    preview_w,
    preview_h,
    mon_x,
    mon_y,
    mon_w,
    gap=8,
    margin=PREVIEW_EDGE_MARGIN_PX,
):
    """Top-left screen position for a hover preview above its card, kept on the monitor (#472).

    A preview taller than the space above the card stops at the top monitor edge.
    """
    mon_x = int(mon_x)
    mon_w = max(1, int(mon_w or 1920))
    pw = max(1, int(preview_w))
    raw_x = int(round(float(card_x) + (float(card_w) - float(pw)) / 2.0))
    left = mon_x + int(margin)
    right = max(left, mon_x + mon_w - pw - int(margin))
    px = max(left, min(right, raw_x))
    py = max(int(mon_y), int(card_y) - max(1, int(preview_h)) - max(0, int(gap)))
    return (px, py)


def snapshot_view_is_stale(snapshot, hypr):
    """True when a workspace or monitor event arrived after this snapshot's fetch began (#564)."""
    return len(snapshot) > 3 and snapshot[3] != hypr.view_seq


class CoalescingBackgroundWorker:
    """Runs a blocking fetch function on a daemon thread and coalesces overlapping requests."""

    def __init__(self, fetch_fn, apply_fn, dispatch_fn):
        self._fetch_fn = fetch_fn
        self._apply_fn = apply_fn
        self._dispatch_fn = dispatch_fn
        self._lock = threading.Lock()
        self._running = False
        self._pending = False

    def trigger(self):
        with self._lock:
            if self._running:
                self._pending = True
                return False
            self._running = True
            self._pending = False
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def _run(self):
        while True:
            try:
                result = self._fetch_fn()
            except Exception:
                result = None
            if result is not None:
                try:
                    self._dispatch_fn(self._apply_fn, result)
                except Exception:
                    pass
            with self._lock:
                if self._pending:
                    self._pending = False
                    continue
                self._running = False
                return


def compute_input_rects(pill_allocations, extra_rects=None):
    """Compute list of valid (x, y, w, h) integer rects for window input_shape_combine_region."""
    rects = []
    for item in pill_allocations or ():
        if len(item) == 5:
            visible, x, y, w, h = item
            if not visible:
                continue
        else:
            x, y, w, h = item
        iw, ih = int(round(w)), int(round(h))
        if iw > 0 and ih > 0:
            rects.append((int(round(x)), int(round(y)), iw, ih))
    for rect in extra_rects or ():
        if rect is None:
            continue
        x, y, w, h = rect
        iw, ih = int(round(w)), int(round(h))
        if iw > 0 and ih > 0:
            rects.append((int(round(x)), int(round(y)), iw, ih))
    return rects


class RealtimeSignalBridge:
    """Async-signal-safe bridge for POSIX realtime signals (SIGRTMIN+8/9/10).

    GLib.unix_signal_add only accepts SIGHUP/SIGINT/SIGTERM/SIGUSR1/SIGUSR2/SIGWINCH.
    This bridge installs Python signal handlers that write a single byte into a
    non-blocking self-pipe so GLib's IO watch (or manual drain() in tests) wakes
    immediately and runs callbacks on the main thread.
    """

    def __init__(self):
        self._r_fd, self._w_fd = os.pipe()
        os.set_blocking(self._r_fd, False)
        os.set_blocking(self._w_fd, False)
        self._callbacks = {}
        self._sig_to_code = {}
        self._prev_handlers = {}
        self._closed = False

    @property
    def read_fd(self):
        return self._r_fd

    def register(self, sig, callback):
        code = len(self._callbacks) + 1
        if code > 255:
            raise ValueError("too many registered signals")
        self._callbacks[code] = callback
        self._sig_to_code[sig] = code
        byte_payload = bytes([code])

        def _handler(_signum, _frame):
            if self._closed:
                return
            try:
                os.write(self._w_fd, byte_payload)
            except OSError:
                pass

        self._prev_handlers[sig] = signal.signal(sig, _handler)

    def drain(self):
        """Read pending signal bytes and invoke their callbacks once per batch."""
        if self._closed:
            return 0
        codes = []
        while True:
            try:
                chunk = os.read(self._r_fd, 64)
            except BlockingIOError:
                break
            except OSError:
                break
            if not chunk:
                break
            codes.extend(chunk)
        ran = 0
        for code in dict.fromkeys(codes):
            cb = self._callbacks.get(code)
            if cb is not None:
                cb()
                ran += 1
        return ran

    def close(self):
        if self._closed:
            return
        self._closed = True
        for sig, prev in self._prev_handlers.items():
            try:
                signal.signal(sig, prev)
            except (OSError, ValueError):
                pass
        self._prev_handlers.clear()
        for fd in (self._r_fd, self._w_fd):
            try:
                os.close(fd)
            except OSError:
                pass


class MonitorWindowRegistry:
    """Retains Gdk.Monitor wrappers alongside their (top_w, bot_w) windows to prevent leaks."""

    def __init__(self):
        self._entries = {}

    def attach(self, monitor, top_w, bot_w):
        if monitor in self._entries:
            return False
        self._entries[monitor] = (monitor, top_w, bot_w)
        return True

    def detach(self, monitor):
        entry = self._entries.pop(monitor, None)
        if entry is None:
            return None
        _mon, top_w, bot_w = entry
        for w in (top_w, bot_w):
            if w is not None and hasattr(w, "destroy"):
                w.destroy()
        return (top_w, bot_w)

    def contains(self, monitor):
        return monitor in self._entries

    def pairs(self):
        return [(top_w, bot_w) for (_m, top_w, bot_w) in self._entries.values()]

    def items(self):
        return list(self._entries.values())

    def __len__(self):
        return len(self._entries)


# ────────────────────────────────────────── GTK3 + gtk-layer-shell + Cairo Runtime ──


def _draw_superellipse_pill(
    cr, x, y, w, h, radii, visible_edges, cfg, palette, border_angle_deg, active=False
):
    """Draw a Hyprland-matched superellipse pill with matugen border gradient & outer ring.

    (x, y, w, h) should already be inset via compute_pill_draw_rect so the outer ring and
    border stroke stay completely inside the widget allocation with zero clipping.
    """
    import cairo  # imported lazily so CLI/unit tests never require pycairo on headless hosts

    power = float(cfg.get("rounding_power", SUPER_ROUNDING_POWER))
    border_w = max(0.0, float(cfg.get("border_size", BORDER_SIZE)))
    ring_w = outer_ring_width(cfg)
    # Match Hyprland window geometry: radii is the configured inner surface corner radius
    # (decoration:rounding), scaled by rounding_power / 2 as Hyprland renders it; the gradient
    # border centerline sits border_w / 2 outward and the outer ring sits ring_offset further
    # outward, keeping surface, gradient border, and outer black ring strictly concentric.
    radii = hyprland_corner_radii(radii, power)
    has_ring = bool(cfg.get("outer_border_ring", True)) and ring_w > 0

    def trace_path(points):
        cr.new_path()
        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.close_path()

    vis_l = bool(visible_edges.get("left", True))
    vis_r = bool(visible_edges.get("right", True))
    vis_t = bool(visible_edges.get("top", True))
    vis_b = bool(visible_edges.get("bottom", True))

    def outline(offset, radius_grow):
        """Superellipse outline offset outward from the border centerline on visible edges.

        Screen-flush edges stay on the centerline, which is the screen edge there, so the
        surface, border, and ring all end flush with no corner notch.
        """
        left = offset if vis_l else 0.0
        right = offset if vis_r else 0.0
        top = offset if vis_t else 0.0
        bottom = offset if vis_b else 0.0
        return rounded_rect_points(
            x - left,
            y - top,
            w + left + right,
            h + top + bottom,
            concentric_outer_radii(radii, radius_grow),
            power=power,
            segments=24,
        )

    # Fill nested superellipses instead of stroking them. A Cairo stroke is offset along the
    # curve normal, and for rounding_power 10 that parallel curve cuts ~0.34px deeper on the
    # corner diagonal than Hyprland's outer edge, which is itself a superellipse of the outer
    # radius (border.frag uses the same Lp distance for radiusOuter). Each band is therefore the
    # area between two superellipses: outer ring, gradient border, then the inner surface.
    half_border = border_w / 2.0
    inner_pts = outline(-half_border, 0.0)
    if not inner_pts:
        return
    border_outer_pts = outline(half_border, border_w)
    ring_outer_pts = outline(half_border + ring_w, border_w + ring_w) if has_ring else None

    def append_path(points):
        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.close_path()

    def fill_band(outer_pts, inner_pts):
        # Annulus between two superellipses, so the band never paints under the translucent
        # interior that is filled afterwards.
        cr.new_path()
        append_path(outer_pts)
        if inner_pts:
            append_path(inner_pts)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.fill()
        cr.set_fill_rule(cairo.FILL_RULE_WINDING)

    if ring_outer_pts and border_outer_pts:
        cr.set_source_rgba(*OUTER_RING_COLOR)
        fill_band(ring_outer_pts, border_outer_pts)

    if border_w > 0 and border_outer_pts:
        x0, y0, x1, y1 = border_gradient_endpoints(w, h, border_angle_deg)
        grad = cairo.LinearGradient(x + x0, y + y0, x + x1, y + y1)
        start_color, end_color = pill_border_gradient_colors(palette, active=active)
        pr, pg, pb, pa = hex_to_rgba(start_color, 0.92)
        tr, tg, tb, ta = hex_to_rgba(end_color, 0.92)
        grad.add_color_stop_rgba(0.0, pr, pg, pb, pa)
        grad.add_color_stop_rgba(1.0, tr, tg, tb, ta)
        cr.set_source(grad)
        fill_band(border_outer_pts, inner_pts)

    sr, sg, sb, sa = hex_to_rgba(palette.get("surface", DEFAULT_PALETTE["surface"]), 0.88)
    trace_path(inner_pts)
    cr.set_source_rgba(sr, sg, sb, sa)
    cr.fill()


def _draw_held_drag_card(cr, anim, cfg, palette, border_angle_deg=45.0):
    """Draw the floating lifted held taskbar card and optional reorder insertion bar."""
    import cairo  # imported lazily so CLI/unit tests never require pycairo on headless hosts

    if anim is None or not anim.is_active:
        return

    power = float(cfg.get("rounding_power", SUPER_ROUNDING_POWER))
    r_big, _r_grp, _r_ws = concentric_inner_card_radii(cfg.get("rounding", SUPER_ROUNDING))
    r_card = hyprland_corner_radius(max(3.0, float(r_big)), power)

    def trace_path(points):
        cr.new_path()
        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.close_path()

    def append_path(points):
        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.close_path()

    if anim.phase == "dragging" and anim.insertion_x is not None:
        ix = float(anim.insertion_x)
        iy = float(anim.insertion_y) + 2.0
        ih = max(12.0, float(anim.insertion_h) - 4.0)
        bar_pts = rounded_rect_points(
            ix - 1.5, iy, 3.0, ih, (1.5, 1.5, 1.5, 1.5), power=power, segments=8
        )
        if bar_pts:
            trace_path(bar_pts)
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.55)
            cr.set_line_width(2.0)
            cr.stroke_preserve()
            pr, pg, pb, _ = hex_to_rgba(
                palette.get("primary", DEFAULT_PALETTE["primary"]), 0.98
            )
            cr.set_source_rgba(pr, pg, pb, 0.98)
            cr.fill()

    x, y, w, h = anim.current_rect()
    if w <= 2.0 or h <= 2.0:
        return
    alpha = max(0.0, min(1.0, float(anim.opacity)))
    if alpha <= 0.01:
        return
    lift = max(0.0, min(1.0, float(anim.lift)))
    grow_x = 1.5 * lift
    grow_y = 0.75 * lift
    dx = x - grow_x
    dy = y - grow_y
    dw = w + 2.0 * grow_x
    dh = h + 2.0 * grow_y
    radii = (r_card, r_card, r_card, r_card)

    cr.save()

    if lift > 0.02:
        for spread, s_alpha in ((4.0, 0.14), (2.2, 0.22), (1.0, 0.30)):
            s_pts = rounded_rect_points(
                dx - spread * 0.5,
                dy + 1.5 * lift,
                dw + spread,
                dh + spread * 0.7,
                concentric_outer_radii(radii, spread * 0.5),
                power=power,
                segments=16,
            )
            if s_pts:
                trace_path(s_pts)
                cr.set_source_rgba(0.0, 0.0, 0.0, s_alpha * lift * alpha)
                cr.fill()

    card_pts = rounded_rect_points(dx, dy, dw, dh, radii, power=power, segments=20)
    if not card_pts:
        cr.restore()
        return

    gx0, gy0, gx1, gy1 = border_gradient_endpoints(dw, dh, 45.0)
    fill_grad = cairo.LinearGradient(dx + gx0, dy + gy0, dx + gx1, dy + gy1)
    p_col = palette.get("primary", DEFAULT_PALETTE["primary"])
    t_col = palette.get("tertiary", DEFAULT_PALETTE["tertiary"])
    pr, pg, pb, _ = hex_to_rgba(p_col, 1.0)
    tr, tg, tb, _ = hex_to_rgba(t_col, 1.0)
    fill_alpha = (0.78 if anim.minimized else 0.98) * alpha
    fill_grad.add_color_stop_rgba(0.0, pr, pg, pb, fill_alpha)
    fill_grad.add_color_stop_rgba(1.0, tr, tg, tb, fill_alpha)
    trace_path(card_pts)
    cr.set_source(fill_grad)
    cr.fill()

    # Outlines are filled bands between superellipses, not strokes: a stroke's normal offset
    # distorts the rounding_power 10 corner diagonal (#406).
    def band_outline(grow):
        if grow >= 0.0:
            band_radii = concentric_outer_radii(radii, grow)
        else:
            # Inset: shrink each rounded corner by the inset; square corners stay square.
            band_radii = tuple(
                max(0.0, float(r) + grow) if float(r) > 0.0 else 0.0 for r in radii
            )
        return rounded_rect_points(
            dx - grow,
            dy - grow,
            dw + 2.0 * grow,
            dh + 2.0 * grow,
            band_radii,
            power=power,
            segments=20,
        )

    # Dark outline: previously a 1.5px stroke centred 1.0px outside the card (0.25px to 1.75px).
    outer_pts = band_outline(1.75)
    if outer_pts:
        inner_dark = band_outline(0.25)
        cr.new_path()
        append_path(outer_pts)
        if inner_dark:
            append_path(inner_dark)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.set_source_rgba(0.0, 0.0, 0.0, (0.45 + 0.35 * lift) * alpha)
        cr.fill()
        cr.set_fill_rule(cairo.FILL_RULE_WINDING)

    bx0, by0, bx1, by1 = border_gradient_endpoints(dw, dh, border_angle_deg)
    ring_grad = cairo.LinearGradient(dx + bx0, dy + by0, dx + bx1, dy + by1)
    ring_grad.add_color_stop_rgba(0.0, pr, pg, pb, 0.95 * alpha)
    ring_grad.add_color_stop_rgba(1.0, tr, tg, tb, 0.95 * alpha)

    # Gradient outline: previously a 1.5px stroke centred on the card edge (-0.75px to 0.75px).
    # Drawn as an annulus after the card fill so the translucent interior keeps its own alpha.
    grad_outer = band_outline(0.75)
    grad_inner = band_outline(-0.75)
    if grad_outer:
        cr.new_path()
        append_path(grad_outer)
        if grad_inner:
            append_path(grad_inner)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.set_source(ring_grad)
        cr.fill()
        cr.set_fill_rule(cairo.FILL_RULE_WINDING)

    trace_path(card_pts)
    cr.clip()

    pad_l = 10.0
    pad_r = 10.0
    cursor_x = dx + pad_l
    if anim.pixbuf is not None:
        try:
            from gi.repository import Gdk

            iw = float(anim.pixbuf.get_width())
            ih = float(anim.pixbuf.get_height())
            iy = dy + (dh - ih) / 2.0
            Gdk.cairo_set_source_pixbuf(cr, anim.pixbuf, cursor_x, iy)
            cr.paint_with_alpha(alpha)
            cursor_x += iw + 4.0
        except Exception:
            pass

    if anim.label:
        avail_w = max(8.0, (dx + dw - pad_r) - cursor_x)
        text_col = palette.get(
            "urgent" if anim.urgent else "surface", DEFAULT_PALETTE["surface"]
        )
        tr_c, tg_c, tb_c, _ = hex_to_rgba(text_col, alpha)
        cr.set_source_rgba(tr_c, tg_c, tb_c, alpha)
        drawn_pango = False
        try:
            import gi

            gi.require_version("Pango", "1.0")
            gi.require_version("PangoCairo", "1.0")
            from gi.repository import Pango, PangoCairo

            layout = PangoCairo.create_layout(cr)
            desc = Pango.FontDescription.from_string(
                "Maple Mono NF, JetBrainsMono Nerd Font, Noto Sans, sans-serif Italic"
            )
            desc.set_absolute_size(int(14 * Pango.SCALE))
            if anim.urgent:
                desc.set_weight(Pango.Weight.BOLD)
            layout.set_font_description(desc)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            layout.set_width(int(avail_w * Pango.SCALE))
            layout.set_text(anim.label, -1)
            _ink, logical = layout.get_pixel_extents()
            ty = dy + (dh - logical.height) / 2.0
            cr.move_to(cursor_x, ty)
            PangoCairo.show_layout(cr, layout)
            drawn_pango = True
        except Exception:
            drawn_pango = False

        if not drawn_pango:
            cr.select_font_face(
                "sans-serif", cairo.FONT_SLANT_ITALIC, cairo.FONT_WEIGHT_NORMAL
            )
            cr.set_font_size(13.0)
            ext = cr.text_extents(anim.label)
            ty = dy + (dh + ext.height) / 2.0
            cr.move_to(cursor_x, ty)
            cr.show_text(anim.label)

    cr.restore()


SNI_WATCHER_BUS_NAME = "org.kde.StatusNotifierWatcher"
SNI_WATCHER_OBJ_PATH = "/StatusNotifierWatcher"
SNI_WATCHER_XML = """
<node>
  <interface name="org.kde.StatusNotifierWatcher">
    <method name="RegisterStatusNotifierItem">
      <arg name="service" type="s" direction="in"/>
    </method>
    <method name="RegisterStatusNotifierHost">
      <arg name="service" type="s" direction="in"/>
    </method>
    <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
    <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
    <property name="ProtocolVersion" type="i" access="read"/>
    <signal name="StatusNotifierItemRegistered">
      <arg name="service" type="s"/>
    </signal>
    <signal name="StatusNotifierItemUnregistered">
      <arg name="service" type="s"/>
    </signal>
    <signal name="StatusNotifierHostRegistered"/>
  </interface>
</node>
"""



def discover_hyprland_signature(rt_dir=None):
    """Return HYPRLAND_INSTANCE_SIGNATURE, discovering the newest live socket if unset."""
    rt = rt_dir or runtime_dir()
    hypr_root = os.path.join(rt, "hypr")
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or ""
    if sig:
        inst = os.path.join(hypr_root, sig)
        if os.path.exists(os.path.join(inst, ".socket.sock")) or os.path.exists(
            os.path.join(inst, ".socket2.sock")
        ):
            return sig
    if not os.path.isdir(hypr_root):
        return sig
    newest_sig = ""
    newest_mtime = -1.0
    try:
        for name in os.listdir(hypr_root):
            inst = os.path.join(hypr_root, name)
            if not os.path.isdir(inst):
                continue
            if not (
                os.path.exists(os.path.join(inst, ".socket.sock"))
                or os.path.exists(os.path.join(inst, ".socket2.sock"))
            ):
                continue
            try:
                mtime = os.path.getmtime(inst)
            except OSError:
                mtime = 0.0
            if mtime > newest_mtime:
                newest_mtime = mtime
                newest_sig = name
    except OSError:
        return sig
    return newest_sig or sig


def wait_for_graphical_display(Gdk, Gtk, timeout_sec=10.0, interval_sec=0.2):
    """Wait briefly at early login for Wayland/GDK display readiness instead of exiting at once."""
    display = Gdk.Display.get_default()
    if display is not None:
        return display
    deadline = time.monotonic() + max(0.0, float(timeout_sec))
    rt = runtime_dir()
    while True:
        if not os.environ.get("WAYLAND_DISPLAY") and os.path.isdir(rt):
            try:
                for name in sorted(os.listdir(rt)):
                    if name.startswith("wayland-") and not name.endswith(".lock"):
                        os.environ["WAYLAND_DISPLAY"] = name
                        break
            except OSError:
                pass
        try:
            Gtk.init_check([])
        except Exception:
            pass
        display = Gdk.Display.get_default()
        if display is not None:
            return display
        try:
            display = Gdk.Display.open(None)
        except Exception:
            display = None
        if display is not None:
            return display
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval_sec)


DBUSMENU_IFACE = "com.canonical.dbusmenu"
TRAY_MENU_GAP = 4
TRAY_MENU_PAD = 4
TRAY_MENU_TIMEOUT_MS = 1500


def compute_tray_backdrop_margins(cfg):
    """Return (top_margin, bottom_margin) for TrayMenuBackdrop so bar buttons stay clickable.

    When bars are always visible, exclusive_zone=0 on the backdrop lets the compositor
    exclude their reserved strips automatically. When auto_hide is enabled, bars reserve
    0 exclusive zone, so the backdrop leaves explicit margins for shown bars.
    """
    if not isinstance(cfg, dict) or not cfg.get("auto_hide", False):
        return 0, 0
    bar_h = max(0, int(cfg.get("bar_height", BAR_HEIGHT) or BAR_HEIGHT))
    top_m = bar_h if cfg.get("show_top", True) else 0
    bot_m = bar_h if cfg.get("show_bottom", True) else 0
    return top_m, bot_m


def dbusmenu_label_text(label):
    """Strip dbusmenu mnemonic underscores ("_Open" -> "Open", "__" -> "_")."""
    text = str(label or "")
    out = []
    i = 0
    while i < len(text):
        if text[i] == "_":
            if i + 1 < len(text) and text[i + 1] == "_":
                out.append("_")
                i += 2
                continue
            i += 1
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _dbusmenu_plain(value):
    unpack = getattr(value, "unpack", None)
    if callable(unpack):
        try:
            return _dbusmenu_plain(unpack())
        except Exception:
            return value
    if isinstance(value, dict):
        return {str(k): _dbusmenu_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_dbusmenu_plain(v) for v in value]
    return value


def parse_dbusmenu_layout(layout):
    """Turn a com.canonical.dbusmenu GetLayout node (id, props, children) into a dict tree.

    Accepts plain tuples/lists or GLib.Variant values. Invisible items are dropped.
    """
    node = _dbusmenu_plain(layout)
    if not isinstance(node, (list, tuple)) or len(node) < 1:
        return None
    try:
        item_id = int(node[0])
    except (TypeError, ValueError):
        return None
    props = node[1] if len(node) > 1 and isinstance(node[1], dict) else {}
    raw_children = node[2] if len(node) > 2 and isinstance(node[2], (list, tuple)) else []
    children = []
    for child in raw_children:
        parsed = parse_dbusmenu_layout(child)
        if parsed is not None and parsed["visible"]:
            children.append(parsed)
    icon_data = props.get("icon-data") or b""
    if isinstance(icon_data, (list, tuple)):
        try:
            icon_data = bytes(int(b) & 0xFF for b in icon_data)
        except (TypeError, ValueError):
            icon_data = b""
    elif not isinstance(icon_data, (bytes, bytearray)):
        icon_data = b""
    try:
        toggle_state = int(props.get("toggle-state", 0) or 0)
    except (TypeError, ValueError):
        toggle_state = 0
    item_type = str(props.get("type", "standard") or "standard")
    return {
        "id": item_id,
        "label": dbusmenu_label_text(props.get("label", "")),
        "enabled": bool(props.get("enabled", True)),
        "visible": bool(props.get("visible", True)),
        "separator": item_type == "separator",
        "toggle_type": str(props.get("toggle-type", "") or ""),
        "toggle_state": toggle_state,
        "submenu": str(props.get("children-display", "") or "") == "submenu" or bool(children),
        "icon_name": str(props.get("icon-name", "") or ""),
        "icon_data": bytes(icon_data),
        "children": children,
    }


def dbusmenu_has_entries(node):
    """True when a parsed layout has at least one visible child to show."""
    return bool(node and node.get("children"))


def _monitor_tuple(monitor_geom):
    if monitor_geom is None:
        return 0, 0, 1920, 1080
    if isinstance(monitor_geom, dict):
        return (
            int(monitor_geom.get("x", 0)),
            int(monitor_geom.get("y", 0)),
            int(monitor_geom.get("width", 1920)),
            int(monitor_geom.get("height", 1080)),
        )
    return tuple(int(v) for v in monitor_geom)


def compute_tray_menu_placement(
    item_rect,
    menu_w,
    menu_h,
    monitor_geom=None,
    bar_height=BAR_HEIGHT,
    bar_edge="bottom",
    gap=TRAY_MENU_GAP,
    pad=TRAY_MENU_PAD,
):
    """Place a tray context menu just outside the bar, aligned with the clicked tray icon.

    Returns layer-shell margins from the monitor's left edge and from the bar's edge, the
    equivalent screen rectangle, and the height the menu may use before it has to scroll.
    """
    mx, my, mw, mh = _monitor_tuple(monitor_geom)
    ix, _iy, _iw, _ih = (int(v) for v in item_rect)
    menu_w = max(1, int(menu_w))
    menu_h = max(1, int(menu_h))
    bh = max(0, int(bar_height))
    edge = "top" if bar_edge == "top" else "bottom"

    min_left = mx + pad
    max_left = mx + mw - pad - menu_w
    left = min_left if max_left < min_left else min(max(ix, min_left), max_left)

    available = max(1, mh - bh - gap - pad)
    height = min(menu_h, available)
    if edge == "bottom":
        margin_bar = bh + gap
        top = my + mh - margin_bar - height
    else:
        margin_bar = bh + gap
        top = my + margin_bar
    return {
        "bar_edge": edge,
        "margin_left": int(left - mx),
        "margin_bar": int(margin_bar),
        "x": int(left),
        "y": int(top),
        "width": int(menu_w),
        "height": int(height),
        "max_height": int(available),
    }


def compute_tray_submenu_placement(parent_rect, row_y, menu_w, menu_h, monitor_geom=None,
                                   pad=TRAY_MENU_PAD):
    """Place a submenu beside its parent menu, level with the row that opened it.

    Opens to the right of the parent, or to its left when there is no room on the right.
    """
    mx, my, mw, mh = _monitor_tuple(monitor_geom)
    px, _py, pw, _ph = (int(v) for v in parent_rect)
    menu_w = max(1, int(menu_w))
    menu_h = max(1, int(menu_h))
    x = px + pw
    side = "right"
    if x + menu_w > mx + mw - pad:
        x = px - menu_w
        side = "left"
    x = min(max(x, mx + pad), max(mx + pad, mx + mw - pad - menu_w))
    available = max(1, mh - 2 * pad)
    height = min(menu_h, available)
    y = int(row_y)
    if y + height > my + mh - pad:
        y = my + mh - pad - height
    y = max(y, my + pad)
    return {
        "side": side,
        "margin_left": int(x - mx),
        "margin_top": int(y - my),
        "x": int(x),
        "y": int(y),
        "width": int(menu_w),
        "height": int(height),
        "max_height": int(available),
    }


def run_bar_daemon():
    """Run the native GTK3 + gtk-layer-shell bar across all connected monitors."""
    install_early_signal_guards()
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkLayerShell

    display = wait_for_graphical_display(Gdk, Gtk)
    if display is None:
        print("demiarch-bar: no graphical display available", file=sys.stderr, flush=True)
        return
    if not GtkLayerShell.is_supported():
        print(
            "demiarch-bar: warning: gtk-layer-shell is not supported on this display "
            f"(GDK_BACKEND={os.environ.get('GDK_BACKEND', 'unset')}, "
            f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', 'unset')})",
            file=sys.stderr,
            flush=True,
        )
    os.makedirs(bar_runtime_dir(), exist_ok=True)
    _atomic_write_text(pid_file_path(), f"{os.getpid()}\n")

    class TitleClip(Gtk.ScrolledWindow):
        """Clips the active title label to the animated card width without ellipsizing (#494)."""

        def __init__(self):
            super().__init__()
            self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER)
            self.set_shadow_type(Gtk.ShadowType.NONE)
            self.set_propagate_natural_width(True)
            self.set_propagate_natural_height(True)

        def do_get_preferred_width(self):
            _minimum, natural = Gtk.ScrolledWindow.do_get_preferred_width(self)
            return 0, natural

        def do_get_preferred_width_for_height(self, height):
            _minimum, natural = Gtk.ScrolledWindow.do_get_preferred_width_for_height(self, height)
            return 0, natural

    class TitlePillBox(Gtk.Box):
        """Active window title card whose width is driven while it expands or contracts (#494)."""

        def __init__(self):
            super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            self.anim_width = None

        def do_get_preferred_width(self):
            minimum, natural = Gtk.Box.do_get_preferred_width(self)
            if self.anim_width is None:
                # Report the natural width as the minimum too, like the plain label did
                # before it sat in a clip container whose minimum is small (#494).
                return natural, natural
            width = max(0, int(round(self.anim_width)))
            return width, width

        def do_get_preferred_width_for_height(self, height):
            return self.do_get_preferred_width()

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
            base = self._base_margins()
            self.inner.set_margin_start(base["start"])
            self.inner.set_margin_end(base["end"])
            self.inner.set_margin_top(base["top"])
            self.inner.set_margin_bottom(base["bottom"])
            self.add(self.inner)
            self.connect("draw", self._on_draw)

        def _base_margins(self):
            return pill_content_margins(self.edge, self.slot, self.app.cfg)

        def _on_draw(self, widget, cr):
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            if w <= 1 or h <= 1:
                return False
            if self.edge == "bottom" and self.slot == "center":
                # Each workspace draws its own pill (WorkspacePill); the container stays clear.
                return False
            radii = pill_corner_radii(
                self.edge,
                self.slot,
                rounding=self.app.cfg["rounding"],
                edge_flush=self.app.cfg["edge_flush"],
                grouped=False,
            )
            edges = pill_visible_edges(
                self.edge, self.slot, edge_flush=self.app.cfg["edge_flush"]
            )
            border_w = self.app.cfg.get("border_size", BORDER_SIZE)
            # Keep edge-flush pill frames flush against the screen edges while self.inner shifts
            # smoothly inside the fixed 44px bar budget.
            px, py, pw, ph = compute_pill_draw_rect(
                w,
                h,
                edges,
                border_w,
                outer_ring=bool(self.app.cfg.get("outer_border_ring", True)),
                outer_ring_size=outer_ring_width(self.app.cfg),
            )
            _draw_superellipse_pill(
                cr,
                px,
                py,
                pw,
                ph,
                radii,
                edges,
                self.app.cfg,
                self.app.palette,
                self.app.border_angle_deg,
            )
            return False

    class WorkspacePill(Gtk.Box):
        """One per-workspace pill (number + inline taskbar cards) with its own Cairo frame."""

        def __init__(self, app_ref, ws_id, index, count, active):
            super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            self.app = app_ref
            self.ws_id = ws_id
            self.index = index
            self.count = count
            self.active = bool(active)
            self.get_style_context().add_class("demiarch-ws-group")
            if self.active:
                self.get_style_context().add_class("active")
            self.set_app_paintable(True)
            # Inactive pills start ACTIVE_WORKSPACE_LIFT_PX below the top so the active one
            # can rise into that headroom; bottom margin stays 0 so pills sit flush on bottom edge.
            self.set_margin_top(0 if self.active else ACTIVE_WORKSPACE_LIFT_PX)
            self.set_margin_bottom(0)
            self.set_margin_start(2)
            self.set_margin_end(2)
            self.inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            super().pack_start(self.inner, False, False, 0)
            self.connect("draw", self._on_draw)

        def pack_item(self, child):
            self.inner.pack_start(child, False, False, 0)

        def _on_draw(self, widget, cr):
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            if w <= 1 or h <= 1:
                return False
            cfg = self.app.cfg
            radii = workspace_pill_corner_radii(
                self.index,
                self.count,
                active=self.active,
                rounding=cfg["rounding"],
                edge_flush=cfg["edge_flush"],
            )
            edges = pill_visible_edges("bottom", "center", edge_flush=cfg["edge_flush"])
            # Side edges between neighbouring workspace pills are always drawn.
            edges = dict(edges)
            edges["left"] = True
            edges["right"] = True
            edges["top"] = True
            border_w = cfg.get("border_size", BORDER_SIZE)
            px, py, pw, ph = compute_pill_draw_rect(
                w,
                h,
                edges,
                border_w,
                outer_ring=bool(cfg.get("outer_border_ring", True)),
                outer_ring_size=outer_ring_width(cfg),
            )
            drag_hover = self.get_style_context().has_class("drag-hover")
            _draw_superellipse_pill(
                cr,
                px,
                py,
                pw,
                ph,
                radii,
                edges,
                cfg,
                self.app.palette,
                self.app.border_angle_deg,
                active=(self.active or drag_hover),
            )
            return False

    class SniTrayHost:
        """Session D-Bus StatusNotifierWatcher + StatusNotifierHost for tray_box."""

        def __init__(self, app_ref):
            self.app = app_ref
            self.state = SniWatcherState()
            self.conn = None
            self._own_id = 0
            self._active_menu = None
            self._active_backdrop = None
            self._active_menu_info = None
            self._active_anchor = None
            self._menu_monitor_geom = None
            self._pending_menu = None
            self._menu_generation = 0
            self._layout_sub_id = 0
            self._reg_id = 0
            self._host_name = f"org.kde.StatusNotifierHost-{os.getpid()}"
            self._sub_ids = []
            self._item_sub_ids = {}
            # Loaded before owning the watcher name: acquisition can run synchronously
            # and must not rewrite the cache before cached items are recovered (#544).
            self._pending_cache = load_sni_tray_cache()
            self.start()

        def start(self):
            try:
                self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            except GLib.Error:
                return
            self.state.register_host(self._host_name)
            self._sub_ids.append(
                self.conn.signal_subscribe(
                    "org.freedesktop.DBus",
                    "org.freedesktop.DBus",
                    "NameOwnerChanged",
                    "/org/freedesktop/DBus",
                    None,
                    Gio.DBusSignalFlags.NONE,
                    self._on_name_owner_changed,
                )
            )
            Gio.bus_own_name_on_connection(
                self.conn, self._host_name, Gio.BusNameOwnerFlags.NONE, None, None
            )
            self._own_id = Gio.bus_own_name_on_connection(
                self.conn,
                SNI_WATCHER_BUS_NAME,
                Gio.BusNameOwnerFlags.NONE,
                self._on_watcher_acquired,
                self._on_watcher_lost,
            )

        def _on_watcher_acquired(self, conn, _name):
            node = Gio.DBusNodeInfo.new_for_xml(SNI_WATCHER_XML)
            self._reg_id = conn.register_object(
                SNI_WATCHER_OBJ_PATH,
                node.interfaces[0],
                self._on_watcher_method_call,
                self._on_watcher_get_property,
                None,
            )
            self._recover_existing_items(conn)

        def _recover_existing_items(self, conn):
            """Re-discover tray items that were running before this bar started (#544)."""
            self._emit_host_registered(conn)
            try:
                conn.call(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "ListNames",
                    None,
                    GLib.VariantType("(as)"),
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                    self._on_list_names,
                )
            except GLib.Error:
                pass
            for bus_name, object_path in list(self._pending_cache):
                self._probe_cached_item(conn, bus_name, object_path)

        def _emit_host_registered(self, conn):
            try:
                conn.emit_signal(
                    None,
                    SNI_WATCHER_OBJ_PATH,
                    SNI_WATCHER_BUS_NAME,
                    "StatusNotifierHostRegistered",
                    None,
                )
            except GLib.Error:
                pass

        def _on_list_names(self, conn, result):
            try:
                names = conn.call_finish(result).unpack()[0]
            except GLib.Error:
                return
            for name in names or ():
                if not isinstance(name, str) or not name.startswith(SNI_ITEM_NAME_PREFIX):
                    continue
                key = f"{name}/StatusNotifierItem"
                if key in self.state.items:
                    continue
                self._probe_sni_item(conn, name, "/StatusNotifierItem", cached=False)

        def _probe_cached_item(self, conn, bus_name, object_path):
            def _on_owner(c, result):
                alive = False
                try:
                    alive = bool(c.call_finish(result).unpack()[0])
                except GLib.Error:
                    alive = False
                if not alive:
                    self._drop_pending_cache(bus_name, object_path)
                    return
                self._probe_sni_item(c, bus_name, object_path, cached=True)

            try:
                conn.call(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "NameHasOwner",
                    GLib.Variant("(s)", (bus_name,)),
                    GLib.VariantType("(b)"),
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                    _on_owner,
                )
            except GLib.Error:
                self._drop_pending_cache(bus_name, object_path)

        def _probe_sni_item(self, conn, bus_name, object_path, cached):
            def _on_props(c, result):
                try:
                    props = c.call_finish(result).unpack()[0]
                except GLib.Error:
                    if cached:
                        self._drop_pending_cache(bus_name, object_path)
                    return
                if not isinstance(props, dict):
                    if cached:
                        self._drop_pending_cache(bus_name, object_path)
                    return
                item_id = str(props.get("Id") or "")
                self._resolve_owner_and_add(c, bus_name, object_path, item_id, cached)

            try:
                conn.call(
                    bus_name,
                    object_path,
                    "org.freedesktop.DBus.Properties",
                    "GetAll",
                    GLib.Variant("(s)", ("org.kde.StatusNotifierItem",)),
                    GLib.VariantType("(a{sv})"),
                    Gio.DBusCallFlags.NONE,
                    1500,
                    None,
                    _on_props,
                )
            except GLib.Error:
                if cached:
                    self._drop_pending_cache(bus_name, object_path)

        def _resolve_owner_and_add(self, conn, bus_name, object_path, item_id, cached):
            def _finish(owner):
                if not owner:
                    if cached:
                        self._drop_pending_cache(bus_name, object_path)
                    return
                if not self._recovered_duplicate(bus_name, object_path, owner, item_id):
                    if object_path == "/StatusNotifierItem":
                        raw = bus_name
                    else:
                        raw = f"{bus_name}{object_path}"
                    self._add_item(raw, owner)
                    info = self.state.items.get(f"{bus_name}{object_path}")
                    if info is not None:
                        info["owner"] = owner
                        stored = self.app.sni_items.get(info["key"])
                        if stored is not None:
                            stored["owner"] = owner
                if cached:
                    self._drop_pending_cache(bus_name, object_path, persist=False)
                    self._persist_sni_cache()

            if bus_name.startswith(":"):
                _finish(bus_name)
                return

            def _on_name_owner(c, result):
                owner = None
                try:
                    owner = c.call_finish(result).unpack()[0]
                except GLib.Error:
                    owner = None
                _finish(owner)

            try:
                conn.call(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "GetNameOwner",
                    GLib.Variant("(s)", (bus_name,)),
                    GLib.VariantType("(s)"),
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                    _on_name_owner,
                )
            except GLib.Error:
                _finish(None)

        def _recovered_duplicate(self, bus_name, object_path, owner, item_id):
            key = f"{bus_name}{object_path}"
            if key in self.state.items:
                return True
            for info in self.state.items.values():
                existing_owner = info.get("owner") or info.get("sender") or ""
                same_owner = bool(owner) and (
                    existing_owner == owner or info.get("service") == owner
                )
                if not same_owner:
                    continue
                if info.get("path") == object_path:
                    return True
                existing_id = str(info.get("id") or "")
                if item_id and existing_id and existing_id == item_id:
                    return True
            return False

        def _drop_pending_cache(self, bus_name, object_path, persist=True):
            pair = (bus_name, object_path)
            if pair in self._pending_cache:
                self._pending_cache = [p for p in self._pending_cache if p != pair]
            if persist:
                self._persist_sni_cache()

        def _persist_sni_cache(self):
            pairs = []
            seen = set()
            for info in self.state.items.values():
                pair = (info.get("service"), info.get("path"))
                if pair[0] and pair[1] and pair not in seen:
                    seen.add(pair)
                    pairs.append(pair)
            for pair in self._pending_cache:
                if pair not in seen:
                    seen.add(pair)
                    pairs.append(pair)
            save_sni_tray_cache(pairs)

        def _on_watcher_lost(self, conn, _name):
            # Another StatusNotifierWatcher owns the name; attach as a host client.
            self._sub_ids.append(
                conn.signal_subscribe(
                    SNI_WATCHER_BUS_NAME,
                    SNI_WATCHER_BUS_NAME,
                    "StatusNotifierItemRegistered",
                    SNI_WATCHER_OBJ_PATH,
                    None,
                    Gio.DBusSignalFlags.NONE,
                    lambda _c, _s, _p, _i, _sig, params: self._add_item(params.unpack()[0], None),
                )
            )
            self._sub_ids.append(
                conn.signal_subscribe(
                    SNI_WATCHER_BUS_NAME,
                    SNI_WATCHER_BUS_NAME,
                    "StatusNotifierItemUnregistered",
                    SNI_WATCHER_OBJ_PATH,
                    None,
                    Gio.DBusSignalFlags.NONE,
                    lambda _c, _s, _p, _i, _sig, params: self._remove_item(params.unpack()[0]),
                )
            )
            try:
                conn.call_sync(
                    SNI_WATCHER_BUS_NAME,
                    SNI_WATCHER_OBJ_PATH,
                    SNI_WATCHER_BUS_NAME,
                    "RegisterStatusNotifierHost",
                    GLib.Variant("(s)", (self._host_name,)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                )
                res = conn.call_sync(
                    SNI_WATCHER_BUS_NAME,
                    SNI_WATCHER_OBJ_PATH,
                    "org.freedesktop.DBus.Properties",
                    "Get",
                    GLib.Variant("(ss)", (SNI_WATCHER_BUS_NAME, "RegisteredStatusNotifierItems")),
                    GLib.VariantType("(v)"),
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                )
                for raw_id in res.unpack()[0] or ():
                    self._add_item(raw_id, None)
            except GLib.Error:
                pass

        def _on_watcher_method_call(
            self, _conn, sender, _obj_path, _iface, method_name, parameters, invocation
        ):
            if method_name == "RegisterStatusNotifierItem":
                raw_id = parameters.unpack()[0]
                self._add_item(raw_id, sender)
                invocation.return_value(None)
            elif method_name == "RegisterStatusNotifierHost":
                host = parameters.unpack()[0]
                self.state.register_host(host)
                try:
                    self.conn.emit_signal(
                        None,
                        SNI_WATCHER_OBJ_PATH,
                        SNI_WATCHER_BUS_NAME,
                        "StatusNotifierHostRegistered",
                        None,
                    )
                except GLib.Error:
                    pass
                invocation.return_value(None)
            else:
                invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.UnknownMethod", f"Unknown method {method_name}"
                )

        def _on_watcher_get_property(self, _conn, _sender, _obj_path, _iface, prop_name):
            if prop_name == "RegisteredStatusNotifierItems":
                return GLib.Variant("as", self.state.registered_item_ids)
            if prop_name == "IsStatusNotifierHostRegistered":
                return GLib.Variant("b", bool(self.state.hosts))
            if prop_name == "ProtocolVersion":
                return GLib.Variant("i", 0)
            return None

        def _on_name_owner_changed(self, _conn, _sender, _path, _iface, _sig, params):
            name, _old_owner, new_owner = params.unpack()
            if new_owner:
                return
            removed = self.state.remove_by_owner(name)
            for key, info in list(self.state.items.items()):
                if info.get("owner") == name:
                    removed.append(self.state.items.pop(key))
            for item in removed:
                self._cleanup_item_subs(item["key"])
                self.app.sni_items.pop(item["key"], None)
            if removed:
                self._persist_sni_cache()
                GLib.idle_add(self.app._rebuild_tray)

        def _cleanup_item_subs(self, key):
            for sid in self._item_sub_ids.pop(key, ()):
                try:
                    self.conn.signal_unsubscribe(sid)
                except GLib.Error:
                    pass

        def _add_item(self, raw_id, sender):
            entry = self.state.register_item(raw_id, sender=sender)
            if not entry:
                return
            key = entry["key"]
            self.app.sni_items[key] = dict(entry)
            if self._reg_id and self.conn:
                try:
                    self.conn.emit_signal(
                        None,
                        SNI_WATCHER_OBJ_PATH,
                        SNI_WATCHER_BUS_NAME,
                        "StatusNotifierItemRegistered",
                        GLib.Variant("(s)", (key,)),
                    )
                except GLib.Error:
                    pass
            subs = []
            for sig_name in ("NewIcon", "NewTitle", "NewStatus", "NewToolTip"):
                subs.append(
                    self.conn.signal_subscribe(
                        entry["service"],
                        "org.kde.StatusNotifierItem",
                        sig_name,
                        entry["path"],
                        None,
                        Gio.DBusSignalFlags.NONE,
                        lambda *_a, k=key: self._fetch_item_props(k),
                    )
                )
            self._item_sub_ids[key] = subs
            self._persist_sni_cache()
            self._fetch_item_props(key)

        def _remove_item(self, key):
            removed = self.state.unregister_item(key)
            self._cleanup_item_subs(key)
            self.app.sni_items.pop(key, None)
            if removed:
                if self._reg_id and self.conn:
                    try:
                        self.conn.emit_signal(
                            None,
                            SNI_WATCHER_OBJ_PATH,
                            SNI_WATCHER_BUS_NAME,
                            "StatusNotifierItemUnregistered",
                            GLib.Variant("(s)", (key,)),
                        )
                    except GLib.Error:
                        pass
                self._persist_sni_cache()
                GLib.idle_add(self.app._rebuild_tray)

        def _fetch_item_props(self, key):
            info = self.app.sni_items.get(key)
            if not info or not self.conn:
                return

            def _done(conn, result):
                try:
                    res = conn.call_finish(result)
                    props = res.unpack()[0]
                except GLib.Error:
                    return
                cur = self.app.sni_items.get(key)
                if cur is None:
                    return
                cur["id"] = str(props.get("Id") or "")
                cur["title"] = str(props.get("Title") or cur["id"] or cur["service"])
                cur["status"] = str(props.get("Status") or "Active")
                cur["icon_name"] = str(props.get("IconName") or "")
                cur["icon_theme_path"] = str(props.get("IconThemePath") or "")
                cur["icon_pixmap"] = props.get("IconPixmap") or []
                cur["menu_path"] = str(props.get("Menu") or "")
                cur["item_is_menu"] = bool(props.get("ItemIsMenu", False))
                tt = props.get("ToolTip")
                if isinstance(tt, (list, tuple)) and len(tt) >= 3:
                    cur["tooltip"] = str(tt[2] or tt[3] if len(tt) > 3 else tt[2] or cur["title"])
                else:
                    cur["tooltip"] = cur["title"]
                self._dedupe_tray_items()
                self.app._rebuild_tray()

            self.conn.call(
                info["service"],
                info["path"],
                "org.freedesktop.DBus.Properties",
                "GetAll",
                GLib.Variant("(s)", ("org.kde.StatusNotifierItem",)),
                GLib.VariantType("(a{sv})"),
                Gio.DBusCallFlags.NONE,
                1500,
                None,
                _done,
            )


        def _dedupe_tray_items(self):
            """Drop the same app recovered under both a unique name and a well-known name."""
            seen = []
            drop = []
            for key, info in list(self.state.items.items()):
                owner = info.get("owner") or info.get("sender") or ""
                item_id = str(info.get("id") or "")
                path = info.get("path")
                dup = False
                for prev in seen:
                    prev_owner = prev.get("owner") or prev.get("sender") or ""
                    if not owner or owner != prev_owner:
                        if not (owner and prev.get("service") == owner):
                            if not (prev_owner and info.get("service") == prev_owner):
                                continue
                    if prev.get("path") == path or (
                        item_id and str(prev.get("id") or "") == item_id
                    ):
                        dup = True
                        break
                if dup:
                    drop.append(key)
                else:
                    seen.append(info)
            for key in drop:
                self._remove_item(key)

        def activate_item(self, info, method, x, y):
            if not self.conn:
                return
            self.conn.call(
                info["service"],
                info["path"],
                "org.kde.StatusNotifierItem",
                method,
                GLib.Variant("(ii)", (int(x), int(y))),
                None,
                Gio.DBusCallFlags.NONE,
                1000,
                None,
                None,
            )

        def scroll_item(self, info, delta, orientation):
            if not self.conn:
                return
            self.conn.call(
                info["service"],
                info["path"],
                "org.kde.StatusNotifierItem",
                "Scroll",
                GLib.Variant("(is)", (int(delta), str(orientation))),
                None,
                Gio.DBusCallFlags.NONE,
                1000,
                None,
                None,
            )

        def popup_menu(self, info, event, widget=None):
            """Open a tray item's context menu once its dbusmenu layout has arrived (#397).

            Nothing is mapped before GetLayout returns, so the menu is never shown empty.
            Items without a dbusmenu, or whose layout is empty or fails, fall back to the
            StatusNotifierItem ContextMenu call.
            """
            self.close_tray_menu()
            self.close_other_panel_for_tray_menu()
            x_root = int(getattr(event, "x_root", 0) or 0)
            y_root = int(getattr(event, "y_root", 0) or 0)
            menu_path = str(info.get("menu_path") or "")
            # "/" is the D-Bus null object path some items report when they have no dbusmenu.
            if not self.conn or not menu_path or menu_path == "/":
                self.activate_item(info, "ContextMenu", x_root, y_root)
                return True
            anchor = self._tray_anchor(widget, x_root, y_root)
            self._menu_generation += 1
            generation = self._menu_generation
            self._pending_menu = {
                "generation": generation,
                "info": dict(info),
                "menu_path": menu_path,
                "anchor": anchor,
                "x_root": x_root,
                "y_root": y_root,
            }
            service = info["service"]

            def _after_about_to_show(conn, result):
                try:
                    conn.call_finish(result)
                except GLib.Error:
                    pass
                if self._pending_is(generation):
                    self._request_layout(generation, service, menu_path)

            # Apps that build their menu on demand refresh it in AboutToShow.
            self.conn.call(
                service,
                menu_path,
                DBUSMENU_IFACE,
                "AboutToShow",
                GLib.Variant("(i)", (0,)),
                GLib.VariantType("(b)"),
                Gio.DBusCallFlags.NONE,
                TRAY_MENU_TIMEOUT_MS,
                None,
                _after_about_to_show,
            )
            return True

        def _pending_is(self, generation):
            pending = self._pending_menu
            return pending is not None and pending["generation"] == generation

        def _request_layout(self, generation, service, menu_path):
            def _on_layout(conn, result):
                pending = self._pending_menu
                if pending is None or pending["generation"] != generation:
                    return
                node = None
                try:
                    res = conn.call_finish(result)
                    node = parse_dbusmenu_layout(res.unpack()[1])
                except GLib.Error:
                    node = None
                self._pending_menu = None
                if not dbusmenu_has_entries(node):
                    self.activate_item(
                        pending["info"], "ContextMenu", pending["x_root"], pending["y_root"]
                    )
                    return
                self._show_tray_menu(pending, node)

            self.conn.call(
                service,
                menu_path,
                DBUSMENU_IFACE,
                "GetLayout",
                GLib.Variant("(iias)", (0, -1, [])),
                GLib.VariantType("(u(ia{sv}av))"),
                Gio.DBusCallFlags.NONE,
                TRAY_MENU_TIMEOUT_MS,
                None,
                _on_layout,
            )

        def _about_to_show(self, item_id):
            menu = self._active_menu_info
            if not self.conn or not menu:
                return
            self.conn.call(
                menu["service"],
                menu["menu_path"],
                DBUSMENU_IFACE,
                "AboutToShow",
                GLib.Variant("(i)", (int(item_id),)),
                GLib.VariantType("(b)"),
                Gio.DBusCallFlags.NONE,
                TRAY_MENU_TIMEOUT_MS,
                None,
                None,
            )

        def _menu_event(self, item_id, event_id):
            menu = self._active_menu_info
            if not self.conn or not menu:
                return
            self.conn.call(
                menu["service"],
                menu["menu_path"],
                DBUSMENU_IFACE,
                "Event",
                GLib.Variant(
                    "(isvu)",
                    (int(item_id), str(event_id), GLib.Variant("i", 0), int(time.time())),
                ),
                None,
                Gio.DBusCallFlags.NONE,
                TRAY_MENU_TIMEOUT_MS,
                None,
                None,
            )

        def _tray_anchor(self, widget, x_root, y_root):
            """Screen rectangle of the clicked tray icon, its monitor, and the bar edge."""
            anchor = {
                "item_rect": (int(x_root), int(y_root), 1, 1),
                "monitor_geom": (0, 0, 1920, 1080),
                "monitor": None,
                "bar_edge": "bottom",
                "bar_height": int(self.app.cfg.get("bar_height", BAR_HEIGHT)),
            }
            if widget is None:
                return anchor
            win = widget.get_toplevel()
            if win is None or not isinstance(win, Gtk.Window):
                return anchor
            coords = widget.translate_coordinates(win, 0, 0)
            alloc = widget.get_allocation()
            mon = getattr(win, "_monitor", None)
            anchor["monitor"] = mon
            anchor["bar_edge"] = getattr(win, "_edge", "bottom") or "bottom"
            if mon is not None and hasattr(mon, "get_geometry"):
                geo = mon.get_geometry()
                anchor["monitor_geom"] = (geo.x, geo.y, geo.width, geo.height)
            if coords is not None and alloc.width > 0 and alloc.height > 0:
                win_h = win.get_allocation().height
                if win_h <= 1:
                    win_h = anchor["bar_height"]
                ox, oy = bar_pill_screen_origin(
                    anchor["bar_edge"], anchor["monitor_geom"], win_h
                )
                anchor["item_rect"] = (
                    int(ox + coords[0]),
                    int(oy + coords[1]),
                    int(alloc.width),
                    int(alloc.height),
                )
            return anchor

        def _show_tray_menu(self, pending, node):
            anchor = pending["anchor"]
            self._active_menu_info = {
                "service": pending["info"]["service"],
                "menu_path": pending["menu_path"],
            }
            self._menu_monitor_geom = anchor["monitor_geom"]
            self._active_anchor = anchor
            backdrop = TrayMenuBackdrop(self, anchor["monitor"])
            menu = TrayMenuWindow(self, node["children"], anchor["monitor"], keyboard=True)
            # Keep references so PyGObject does not collect the windows while they are open.
            self._active_backdrop = backdrop
            self._active_menu = menu
            menu.realize()
            menu.place_root(
                anchor["item_rect"],
                anchor["monitor_geom"],
                anchor["bar_height"],
                anchor["bar_edge"],
            )
            revealed = [False]
            draw_sig = [None]

            def _reveal_menu(*_args):
                if revealed[0]:
                    return False
                revealed[0] = True
                if draw_sig[0] is not None:
                    try:
                        backdrop.disconnect(draw_sig[0])
                    except Exception:
                        pass
                    draw_sig[0] = None
                if self._active_menu is menu:
                    menu.show_all()
                    menu.present()
                return False

            def _on_backdrop_draw(*_args):
                GLib.idle_add(_reveal_menu)
                return False

            draw_sig[0] = backdrop.connect_after("draw", _on_backdrop_draw)
            GLib.timeout_add(80, _reveal_menu)
            backdrop.show_all()
            self._layout_sub_id = self.conn.signal_subscribe(
                pending["info"]["service"],
                DBUSMENU_IFACE,
                "LayoutUpdated",
                pending["menu_path"],
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_layout_updated,
            )

        def _on_layout_updated(self, _conn, _sender, _path, _iface, _sig, _params):
            menu = self._active_menu
            info = self._active_menu_info
            if menu is None or not info or not self.conn:
                return

            def _refreshed(conn, result):
                if self._active_menu is not menu:
                    return
                try:
                    node = parse_dbusmenu_layout(conn.call_finish(result).unpack()[1])
                except GLib.Error:
                    return
                if not dbusmenu_has_entries(node):
                    return
                menu.close_submenu()
                menu.build(node["children"])
                anchor = self._active_anchor
                if anchor is not None:
                    menu.place_root(
                        anchor["item_rect"],
                        anchor["monitor_geom"],
                        anchor["bar_height"],
                        anchor["bar_edge"],
                    )

            self.conn.call(
                info["service"],
                info["menu_path"],
                DBUSMENU_IFACE,
                "GetLayout",
                GLib.Variant("(iias)", (0, -1, [])),
                GLib.VariantType("(u(ia{sv}av))"),
                Gio.DBusCallFlags.NONE,
                TRAY_MENU_TIMEOUT_MS,
                None,
                _refreshed,
            )

        def _panel_record(self):
            """Shared bar-panel pidfile record "APP PID [TOKEN]", or None."""
            rt = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/demiarch-runtime-{os.getuid()}"
            try:
                with open(os.path.join(rt, f"demiarch-bar-panel.{os.getuid()}"), encoding="utf-8") as fh:
                    text = fh.read().strip()
            except OSError:
                return None
            return text or None

        def close_other_panel_for_tray_menu(self):
            """Opening a tray menu closes whichever bar panel is open (one popup at a time)."""
            dg = _import_demiarch_gtk()
            if dg is not None and hasattr(dg, "close_other_bar_panel"):
                try:
                    dg.close_other_bar_panel("tray-menu")
                except Exception:
                    pass
            if dg is not None and hasattr(dg, "close_notification_center"):
                dg.close_notification_center()
            self._panel_record_at_menu_open = self._panel_record()

        def _watch_panel_record(self):
            """Close an open tray menu once another bar panel opens."""
            if self._active_menu is None and self._pending_menu is None:
                return True
            record = self._panel_record()
            if record is not None and record != getattr(self, "_panel_record_at_menu_open", None):
                self.close_tray_menu()
            return True

        def close_tray_menu(self):
            self._pending_menu = None
            self._menu_generation += 1
            if self._layout_sub_id and self.conn:
                try:
                    self.conn.signal_unsubscribe(self._layout_sub_id)
                except GLib.Error:
                    pass
            self._layout_sub_id = 0
            menu = self._active_menu
            self._active_menu = None
            if menu is not None:
                menu.close_submenu()
                menu.destroy()
            backdrop = self._active_backdrop
            self._active_backdrop = None
            if backdrop is not None:
                backdrop.destroy()
            self._active_menu_info = None
            self._active_anchor = None

    class TrayMenuWindow(Gtk.Window):
        """One level of a tray context menu, shown as its own layer-shell surface (#397).

        A GTK3 Gtk.Menu is an xdg_popup of the 44px bar surface; on Wayland that popup is
        constrained to the bar and shows up as a tiny clipped box. A separate layer-shell
        window is placed by the compositor relative to the monitor, so it opens at full
        size just outside the bar, like the native demiArch menus.
        """

        def __init__(self, host, entries, monitor, keyboard=True):
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.host = host
            self.entries = list(entries)
            self.monitor = monitor
            self.rows = []
            self.submenu = None
            self.submenu_row = None
            self.placement = None
            self.set_decorated(False)
            self.set_resizable(False)
            self.set_skip_taskbar_hint(True)
            self.set_app_paintable(True)
            visual = self.get_screen().get_rgba_visual()
            if visual:
                self.set_visual(visual)
            self.get_style_context().add_class("demiarch-tray-menu-window")
            self.use_layer_shell = False
            try:
                if GtkLayerShell.is_supported():
                    GtkLayerShell.init_for_window(self)
                    GtkLayerShell.set_namespace(self, "demiarch-tray-menu")
                    GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
                    GtkLayerShell.set_exclusive_zone(self, -1)
                    GtkLayerShell.set_keyboard_mode(
                        self,
                        GtkLayerShell.KeyboardMode.EXCLUSIVE
                        if keyboard
                        else GtkLayerShell.KeyboardMode.NONE,
                    )
                    if monitor is not None:
                        GtkLayerShell.set_monitor(self, monitor)
                    GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
                    self.use_layer_shell = True
            except Exception:
                self.use_layer_shell = False
            if not self.use_layer_shell:
                self.set_type_hint(Gdk.WindowTypeHint.POPUP_MENU)

            frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            frame.get_style_context().add_class("demiarch-tray-menu")
            self.scroll = Gtk.ScrolledWindow()
            self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.scroll.set_propagate_natural_width(True)
            self.scroll.set_propagate_natural_height(True)
            self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.scroll.add(self.list_box)
            frame.pack_start(self.scroll, True, True, 0)
            self.add(frame)
            self.build(self.entries)
            self.connect("key-press-event", self._on_key_press)

        def build(self, entries):
            self.entries = list(entries)
            for child in list(self.list_box.get_children()):
                self.list_box.remove(child)
            self.rows = []
            for entry in self.entries:
                if entry["separator"]:
                    sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                    self.list_box.pack_start(sep, False, False, 0)
                    continue
                row = self._build_row(entry)
                self.list_box.pack_start(row, False, False, 0)
                self.rows.append(row)
            self.list_box.show_all()

        def _indicator(self, entry):
            kind = entry["toggle_type"]
            if kind == "checkmark":
                return "\u2713" if entry["toggle_state"] == 1 else ""
            if kind == "radio":
                return "\u25cf" if entry["toggle_state"] == 1 else ""
            return ""

        def _icon(self, entry):
            data = entry.get("icon_data") or b""
            if data:
                try:
                    loader = GdkPixbuf.PixbufLoader()
                    loader.write(data)
                    loader.close()
                    pb = loader.get_pixbuf()
                    if pb is not None:
                        if pb.get_width() != 16 or pb.get_height() != 16:
                            pb = pb.scale_simple(16, 16, GdkPixbuf.InterpType.BILINEAR)
                        return Gtk.Image.new_from_pixbuf(pb)
                except Exception:
                    pass
            name = entry.get("icon_name") or ""
            if name:
                return Gtk.Image.new_from_icon_name(name, Gtk.IconSize.MENU)
            return None

        def _build_row(self, entry):
            btn = Gtk.Button()
            btn.set_relief(Gtk.ReliefStyle.NONE)
            btn.get_style_context().add_class("demiarch-tray-menu-item")
            btn.set_sensitive(bool(entry["enabled"]))
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            has_toggles = any(e["toggle_type"] in ("checkmark", "radio") for e in self.entries)
            if has_toggles:
                mark = Gtk.Label(label=self._indicator(entry))
                mark.set_xalign(0.5)
                mark.get_style_context().add_class("demiarch-tray-menu-indicator")
                box.pack_start(mark, False, False, 0)
            icon = self._icon(entry)
            if icon is not None:
                box.pack_start(icon, False, False, 0)
            label = Gtk.Label(label=entry["label"])
            label.set_xalign(0.0)
            box.pack_start(label, True, True, 0)
            if entry["submenu"]:
                arrow = Gtk.Label(label="\u203a")
                box.pack_end(arrow, False, False, 0)
            btn.add(box)
            btn._entry = entry
            btn.connect("clicked", self._on_row_clicked, entry)
            btn.connect("enter-notify-event", self._on_row_enter, entry)
            btn.show_all()
            return btn

        def natural_size(self):
            _min, nat = self.get_preferred_size()
            return max(1, nat.width), max(1, nat.height)

        def limit_height(self, max_height):
            _min, nat = self.scroll.get_preferred_size()
            if nat.height > max_height:
                self.scroll.set_max_content_height(int(max_height))
                self.scroll.set_propagate_natural_height(True)
            else:
                self.scroll.set_max_content_height(-1)

        def place_root(self, item_rect, monitor_geom, bar_height, bar_edge):
            probe = compute_tray_menu_placement(
                item_rect, 1, 1, monitor_geom, bar_height=bar_height, bar_edge=bar_edge
            )
            self.limit_height(probe["max_height"])
            w, h = self.natural_size()
            place = compute_tray_menu_placement(
                item_rect, w, h, monitor_geom, bar_height=bar_height, bar_edge=bar_edge
            )
            self.placement = place
            if self.use_layer_shell:
                GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, place["margin_left"])
                if place["bar_edge"] == "top":
                    GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
                    GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, place["margin_bar"])
                else:
                    GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.BOTTOM, True)
                    GtkLayerShell.set_margin(self, GtkLayerShell.Edge.BOTTOM, place["margin_bar"])
            else:
                self.move(place["x"], place["y"])
            return place

        def place_submenu(self, parent_rect, row_y, monitor_geom):
            probe = compute_tray_submenu_placement(parent_rect, row_y, 1, 1, monitor_geom)
            self.limit_height(probe["max_height"])
            w, h = self.natural_size()
            place = compute_tray_submenu_placement(parent_rect, row_y, w, h, monitor_geom)
            self.placement = place
            if self.use_layer_shell:
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
                GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, place["margin_left"])
                GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, place["margin_top"])
            else:
                self.move(place["x"], place["y"])
            return place

        def screen_rect(self):
            place = self.placement or {"x": 0, "y": 0}
            w, h = self.natural_size()
            return (place["x"], place["y"], w, h)

        def close_submenu(self):
            if self.submenu is not None:
                sub, self.submenu = self.submenu, None
                sub.close_submenu()
                sub.destroy()
            if self.submenu_row is not None:
                self.submenu_row.get_style_context().remove_class("submenu-open")
                self.submenu_row = None

        def open_submenu(self, row, entry):
            if self.submenu_row is row and self.submenu is not None:
                return
            self.close_submenu()
            children = [c for c in entry["children"] if c["visible"]]
            if not children:
                return
            sub = TrayMenuWindow(self.host, children, self.monitor, keyboard=False)
            row_coords = row.translate_coordinates(self, 0, 0) or (0, 0)
            row_y = self.screen_rect()[1] + row_coords[1]
            sub.place_submenu(self.screen_rect(), row_y, self.host._menu_monitor_geom)
            sub.show_all()
            self.submenu = sub
            self.submenu_row = row
            row.get_style_context().add_class("submenu-open")
            self.host._about_to_show(entry["id"])

        def _on_row_clicked(self, row, entry):
            if entry["submenu"]:
                self.open_submenu(row, entry)
                return
            self.host._menu_event(entry["id"], "clicked")
            self.host.close_tray_menu()

        def _on_row_enter(self, row, _event, entry):
            if entry["submenu"] and entry["enabled"]:
                self.open_submenu(row, entry)
            elif self.submenu is not None and self.submenu_row is not row:
                self.close_submenu()
            return False

        def _on_key_press(self, _w, event):
            if event.keyval == Gdk.KEY_Escape:
                self.host.close_tray_menu()
                return True
            return False

    class TrayMenuBackdrop(Gtk.Window):
        """Transparent full-monitor layer surface that closes the tray menu on any click."""

        def __init__(self, host, monitor):
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.host = host
            dg = _import_demiarch_gtk()
            self._dim_color = dg.popup_dim_color() if dg is not None else (0.0, 0.0, 0.0, 0.0)
            self.set_decorated(False)
            self.set_app_paintable(True)
            visual = self.get_screen().get_rgba_visual()
            if visual:
                self.set_visual(visual)
            self.use_layer_shell = False
            try:
                if GtkLayerShell.is_supported():
                    GtkLayerShell.init_for_window(self)
                    GtkLayerShell.set_namespace(self, "demiarch-tray-menu-backdrop")
                    GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
                    # 0 respects the bars' reserved areas so clicking bar buttons (Power,
                    # Settings Hub, etc.) reaches the bar instead of being eaten by the backdrop.
                    GtkLayerShell.set_exclusive_zone(self, 0)
                    cfg = getattr(getattr(host, "app", None), "cfg", None)
                    top_m, bot_m = compute_tray_backdrop_margins(cfg)
                    if top_m:
                        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, top_m)
                    if bot_m:
                        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.BOTTOM, bot_m)
                    GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
                    if monitor is not None:
                        GtkLayerShell.set_monitor(self, monitor)
                    for edge in (
                        GtkLayerShell.Edge.TOP,
                        GtkLayerShell.Edge.BOTTOM,
                        GtkLayerShell.Edge.LEFT,
                        GtkLayerShell.Edge.RIGHT,
                    ):
                        GtkLayerShell.set_anchor(self, edge, True)
                    self.use_layer_shell = True
            except Exception:
                self.use_layer_shell = False
            self.connect("draw", self._on_draw)
            self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            self.connect("button-press-event", self._on_click)
            self.connect("key-press-event", self._on_key)

        def _on_draw(self, _w, cr):
            color = getattr(self, "_dim_color", (0.0, 0.0, 0.0, 0.0))
            cr.set_source_rgba(*color)
            cr.set_operator(1)  # cairo.OPERATOR_SOURCE
            cr.paint()
            return False

        def _on_click(self, *_args):
            self.host.close_tray_menu()
            return True

        def _on_key(self, _w, event):
            if event.keyval == Gdk.KEY_Escape:
                self.host.close_tray_menu()
                return True
            return False

    class TaskbarLabelCap(Gtk.Bin):
        """Caps a taskbar card label at a pixel width so it ellipsizes there (#387).

        Reports min(child, cap) for both minimum and natural width, so a long title never
        asks for more than its budget while a short title keeps its natural width.
        """

        def __init__(self, child):
            super().__init__()
            self._cap = None
            self.add(child)

        def set_cap(self, cap):
            cap = None if cap is None else max(1, int(math.floor(float(cap))))
            if cap != self._cap:
                self._cap = cap
                self.queue_resize()

        def _limit(self, minimum, natural):
            if self._cap is None:
                return minimum, natural
            return min(minimum, self._cap), min(natural, self._cap)

        def do_get_preferred_width(self):
            child = self.get_child()
            if child is None:
                return 0, 0
            return self._limit(*child.get_preferred_width())

        def do_get_preferred_width_for_height(self, height):
            child = self.get_child()
            if child is None:
                return 0, 0
            return self._limit(*child.get_preferred_width_for_height(height))

    class DemiArchBarApp:
        def __init__(self):
            self.cfg = apply_reduced_effects(load_config(resolve_hyprland=True))
            self.palette = load_palette()
            self.hypr = HyprlandState(workspace_count=load_workspace_count())
            self.geom = TaskbarGeometryRegistry()
            self.drag = ChromeDragController()
            self.drag_anim = HeldCardDragAnimator()
            self._drag_anim_timer_id = 0
            self._drag_anim_last_ts = 0.0
            self._drag_anim_win = None
            self._drag_meta = None
            self._pending_ws_rebuild = False
            self.transitions_by_ws = {}
            self.border_angle_deg = 45.0
            # Single owner of initial hidden state (no bar.sh double-toggle).
            self.hidden = os.path.exists(hide_file_path()) or os.path.exists(hidden_state_path())
            if self.hidden:
                _atomic_write_text(hidden_state_path(), "hidden\n")
            self.css_provider = Gtk.CssProvider()
            self.windows_by_monitor = MonitorWindowRegistry()
            self.sni_items = {}
            self.swaync_state = parse_swaync_line("")
            self._rt_bridge = RealtimeSignalBridge()
            self._preview_win = None
            self._preview_hide_id = 0
            self._preview_address = None
            self._pending_input_wins = set()
            self._panel_open = False
            self._panel_checked_at = 0.0
            self._auto_hide_timer_id = 0
            self._panel_worker = CoalescingBackgroundWorker(
                read_bar_panel_open, self._apply_panel_open, GLib.idle_add
            )
            self._anim_timer_id = 0
            self._status_worker = CoalescingBackgroundWorker(
                self._fetch_status_modules_bg, self._apply_status_modules, GLib.idle_add
            )
            self._audio_worker = CoalescingBackgroundWorker(
                read_audio_status, self._apply_audio_status, GLib.idle_add
            )
            self._hypr_worker = CoalescingBackgroundWorker(
                self._fetch_hyprland_snapshot_bg, self._apply_hyprland_snapshot, GLib.idle_add
            )
            self._hypr_snapshot_retried = False
            reload_clock_cache()
            self._apply_css()
            self._setup_signals()
            self._setup_monitors()
            self.sni_host = SniTrayHost(self)
            GLib.timeout_add(150, self.sni_host._watch_panel_record)
            self._refresh_hyprland_snapshot()
            self._start_hyprland_socket_thread()
            self._start_swaync_thread()
            self._start_timers()

        def _apply_css(self):
            css = build_bar_css(self.palette, self.cfg).encode("utf-8")
            self.css_provider.load_from_data(css)
            screen = Gdk.Screen.get_default()
            if screen:
                Gtk.StyleContext.add_provider_for_screen(
                    screen, self.css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )

        def _setup_signals(self):
            unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_toggle_signal)
            unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, self._on_reload_signal)
            unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGHUP, self._on_reload_signal)
            # SIGTERM/SIGINT exit promptly even when the main thread is blocked (#561).
            dg = _import_demiarch_gtk()
            if dg is not None and hasattr(dg, "install_shutdown_signals"):
                dg.install_shutdown_signals(on_shutdown=self._on_quit_signal, quit_loop=False)
            else:
                unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_quit_signal)
                unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_quit_signal)
            # GLib.unix_signal_add rejects SIGRTMIN+8/9/10; use RealtimeSignalBridge + IO watch.
            self._rt_bridge.register(SIG_UPDATES, self._on_updates_signal)
            self._rt_bridge.register(SIG_MODE, self._on_mode_signal)
            self._rt_bridge.register(SIG_APPMENU, self._on_appmenu_signal)
            GLib.io_add_watch(
                self._rt_bridge.read_fd,
                GLib.PRIORITY_DEFAULT,
                GLib.IO_IN,
                self._on_rt_pipe_ready,
            )
            # Replay any signals that arrived during early startup before handlers were live.
            deferred = set(_EARLY_SIGNALS_SEEN)
            _EARLY_SIGNALS_SEEN.clear()
            if signal.SIGUSR2 in deferred or signal.SIGHUP in deferred:
                GLib.idle_add(self._on_reload_signal)
            if signal.SIGUSR1 in deferred:
                GLib.idle_add(self._on_toggle_signal)
            if SIG_UPDATES in deferred or SIG_MODE in deferred:
                GLib.idle_add(self._refresh_status_modules)
            if SIG_APPMENU in deferred:
                GLib.idle_add(self._refresh_top_left)

        def _on_rt_pipe_ready(self, _fd, _condition):
            self._rt_bridge.drain()
            return GLib.SOURCE_CONTINUE

        def _set_bar_window_visible(self, win, visible):
            if win is None:
                return
            if visible:
                child = win.get_child()
                if child is not None:
                    child.show_all()
                win.show()
                self._schedule_input_shape(win)
            else:
                win.hide()

        def _on_toggle_signal(self):
            self.hidden = not self.hidden
            top_vis, bot_vis = compute_bar_visibility(self.hidden, self.cfg)
            for top_w, bot_w in self.windows_by_monitor.pairs():
                self._set_bar_window_visible(top_w, top_vis)
                self._set_bar_window_visible(bot_w, bot_vis)
            if self.hidden:
                self._hide_hover_preview()
                self._stop_anim_timer()
                _atomic_write_text(hidden_state_path(), "hidden\n")
            else:
                try:
                    os.unlink(hidden_state_path())
                except OSError:
                    pass
                self._ensure_anim_timer()
            self._sync_auto_hide_mode()
            record_last_action("hide" if self.hidden else "show")
            return GLib.SOURCE_CONTINUE

        def _on_reload_signal(self):
            reload_clock_cache()
            self.cfg = apply_reduced_effects(load_config(resolve_hyprland=True))
            self.palette = load_palette()
            self.hypr.workspace_count = load_workspace_count()
            self._apply_css()
            top_vis, bot_vis = compute_bar_visibility(self.hidden, self.cfg)
            for top_w, bot_w in self.windows_by_monitor.pairs():
                self._set_bar_window_visible(top_w, top_vis)
                self._set_bar_window_visible(bot_w, bot_vis)
            self._rebuild_workspaces()
            self._refresh_top_left()
            self._refresh_pill_margins()
            # Bar windows are built once with set_size_request, so a changed bar_height has to
            # be applied here. Lowering the minimum does not shrink a taller window, so each
            # window is also resized to the new height.
            bar_h = int(self.cfg.get("bar_height", BAR_HEIGHT))
            for pair in self.windows_by_monitor.pairs():
                for win in pair:
                    if win is None or not hasattr(win, "set_size_request"):
                        continue
                    try:
                        win.set_size_request(-1, bar_h)
                        if hasattr(win, "resize"):
                            width = (
                                win.get_allocated_width()
                                if hasattr(win, "get_allocated_width")
                                else 1
                            )
                            win.resize(max(1, int(width)), bar_h)
                        if hasattr(win, "queue_resize"):
                            win.queue_resize()
                    except Exception:
                        pass
            # A rebuild deferred mid-drag would otherwise leave card widths planned for the
            # previous workspace-pill chrome.
            self._replan_taskbar_card_widths()
            if hasattr(self, "_refresh_clock"):
                self._refresh_clock()
            self._ensure_anim_timer()
            self._queue_redraw_all()
            self._sync_auto_hide_mode()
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
            stop_swaync_watchers()
            self._rt_bridge.close()
            try:
                os.unlink(pid_file_path())
            except OSError:
                pass
            Gtk.main_quit()
            return GLib.SOURCE_REMOVE

        def _schedule_input_shape(self, win):
            if win is None or win in self._pending_input_wins:
                return
            self._pending_input_wins.add(win)

            def _apply():
                self._pending_input_wins.discard(win)
                self._update_window_input_shape(win)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(_apply)

        def _update_window_input_shape(self, win):
            if win is None or not win.get_realized():
                return
            try:
                import cairo
            except ImportError:
                return
            pill_allocs = []
            for pill in getattr(win, "_pills", ()):
                if not pill.get_visible():
                    continue
                coords = pill.translate_coordinates(win, 0, 0)
                if coords is None:
                    continue
                alloc = pill.get_allocation()
                pill_allocs.append((True, coords[0], coords[1], alloc.width, alloc.height))
            rects = compute_input_rects(pill_allocs)
            if (
                self._auto_hide_on()
                and getattr(win, "_autohide", None) is not None
                and win._autohide.progress >= 0.999
            ):
                # Hidden auto-hide bars ignore pointer input; the edge trigger reveals them.
                rects = []
            region = cairo.Region()
            for rx, ry, rw, rh in rects:
                region.union(cairo.RectangleInt(rx, ry, rw, rh))
            win.input_shape_combine_region(region)

        def _configure_layer_window(self, win, monitor, edge):
            GtkLayerShell.init_for_window(win)
            # Keep Layer.BOTTOM so rofi-backdrop.py (Layer.TOP) blurs/dims and catches clicks
            # over the bar strips while rofi (Layer.OVERLAY) is open.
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
            GtkLayerShell.set_exclusive_zone(
                win, compute_bar_exclusive_zone(self.cfg)
            )
            win.set_decorated(False)
            win.set_app_paintable(True)
            win.get_style_context().add_class("demiarch-bar-window")
            visual = win.get_screen().get_rgba_visual()
            if visual:
                win.set_visual(visual)
            win.connect("size-allocate", lambda w, _a: self._schedule_input_shape(w))
            win.connect("configure-event", lambda w, _e: (self._schedule_input_shape(w), False)[1])
            win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            win.connect("button-press-event", self._on_bar_button_press)

        def _dismiss_tray_menu(self):
            sni = getattr(self, "sni_host", None)
            if sni is not None and (sni._active_menu is not None or sni._pending_menu is not None):
                sni.close_tray_menu()

        def _on_bar_button_press(self, *_args):
            self._dismiss_tray_menu()
            return False

        def _launch_bar_cmd(self, cmd):
            self._dismiss_tray_menu()
            _spawn_detached(cmd)

        def _launch_bar_panel(self, source, cmd):
            self._dismiss_tray_menu()
            _spawn_bar_panel(source, cmd)

        def _make_apps_button(self):
            apps_btn = Gtk.Button()
            apps_btn.get_style_context().add_class("demiarch-btn")
            apps_btn.get_style_context().add_class("demiarch-apps-btn")
            apps_btn.set_size_request(51, -1)
            apps_btn.set_tooltip_text("All your programs (Super+Space)")
            svg = resolve_mark_svg_path()
            loaded = False
            if svg:
                try:
                    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(svg, 23, 26, True)
                    img = Gtk.Image.new_from_pixbuf(pixbuf)
                    apps_btn.set_image(img)
                    apps_btn.set_always_show_image(True)
                    loaded = True
                except GLib.Error:
                    loaded = False
            if not loaded:
                apps_btn.set_label("dA")
            apps_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_cmd(
                    [os.path.join(config_home(), "hypr", "launcher.sh"), "--anchor", "southwest"]
                ),
            )
            return apps_btn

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
            settings_btn.get_style_context().add_class("demiarch-grad-card")
            settings_btn.get_style_context().add_class("demiarch-top-left-card")
            settings_btn.get_style_context().add_class("demiarch-settings-btn")
            settings_btn.set_tooltip_text("demiArch settings")
            settings_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_cmd(
                    [os.path.join(config_home(), "hypr", "settings.sh"), "window"]
                ),
            )
            left_pill.inner.pack_start(settings_btn, False, False, 0)

            title_box = TitlePillBox()
            title_box.get_style_context().add_class("demiarch-grad-card")
            title_box.get_style_context().add_class("demiarch-top-left-card")
            title_box.get_style_context().add_class("demiarch-title-card")
            title_lbl = Gtk.Label(label="")
            title_lbl.set_ellipsize(3)
            title_lbl.set_max_width_chars(MAX_TITLE_LEN)
            # The clip keeps the label at its full width and cuts it off at the card edge
            # while the card width animates (#494).
            title_clip = TitleClip()
            title_clip.add(title_lbl)
            title_box.pack_start(title_clip, True, True, 0)
            title_box._title_clip = title_clip
            title_box._title_label = title_lbl
            title_box.set_no_show_all(True)
            title_box.set_visible(False)
            left_pill.inner.pack_start(title_box, False, False, 0)

            menu_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            menu_box.set_no_show_all(True)
            menu_box.set_visible(False)
            left_pill.inner.pack_start(menu_box, False, False, 0)

            date_btn = Gtk.Button(label=format_date_card())
            date_btn.get_style_context().add_class("demiarch-btn")
            date_btn.get_style_context().add_class("demiarch-grad-card")
            date_btn.get_style_context().add_class("demiarch-clock-date")
            date_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_panel(
                    "calendar-date",
                    [os.path.join(config_home(), "hypr", "calendar-panel.py")],
                ),
            )
            time_btn = Gtk.Button(label=format_time_card())
            time_btn.get_style_context().add_class("demiarch-btn")
            time_btn.get_style_context().add_class("demiarch-grad-card")
            time_btn.get_style_context().add_class("demiarch-clock-time")
            time_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_panel(
                    "calendar-time",
                    [os.path.join(config_home(), "hypr", "calendar-panel.py")],
                ),
            )
            center_pill.inner.pack_start(date_btn, False, False, 0)
            center_pill.inner.pack_start(time_btn, False, False, 0)

            power_btn = Gtk.Button(label="⏻")
            power_btn.get_style_context().add_class("demiarch-btn")
            power_btn.get_style_context().add_class("demiarch-grad-card")
            power_btn.get_style_context().add_class("demiarch-power-btn")
            power_btn.set_tooltip_text("Lock, log out, restart or shut down")
            power_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_cmd(
                    [os.path.join(config_home(), "hypr", "power.sh"), "--anchor", "northeast"]
                ),
            )
            right_pill.inner.pack_start(power_btn, False, False, 0)

            root.pack_start(left_pill, False, False, 0)
            root.set_center_widget(center_pill)
            root.pack_end(right_pill, False, False, 0)
            win.add(root)
            self._wire_bar_pointer(win, "top")
            win._monitor = monitor
            win._pills = (left_pill, center_pill, right_pill)
            for p in win._pills:
                p.connect("size-allocate", lambda _p, _a, w=win: self._schedule_input_shape(w))
            win._widgets = {
                "settings": settings_btn,
                "title_box": title_box,
                "title": title_lbl,
                "menu_box": menu_box,
                "date": date_btn,
                "time": time_btn,
            }
            self._update_card_position_classes([settings_btn])
            root.show_all()
            top_vis, _bot_vis = compute_bar_visibility(self.hidden, self.cfg)
            if top_vis:
                win.show()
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

            apps_btn = self._make_apps_button()
            left_pill.inner.pack_start(apps_btn, False, False, 0)

            ws_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            center_pill.inner.pack_start(ws_box, False, False, 0)

            tray_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            tray_box.get_style_context().add_class("demiarch-tray-box")
            tray_box.set_no_show_all(True)
            tray_box.set_visible(False)

            mode_btn = Gtk.Button(label="Float")
            for cls in ("demiarch-btn", "demiarch-grad-card", "demiarch-bot-right-card"):
                mode_btn.get_style_context().add_class(cls)
            mode_btn.connect("clicked", lambda *_: self._launch_bar_cmd(["demiarch", "mode", "toggle"]))

            upd_btn = Gtk.Button(label="")
            for cls in ("demiarch-btn", "demiarch-grad-card", "demiarch-bot-right-card"):
                upd_btn.get_style_context().add_class(cls)
            upd_btn.set_no_show_all(True)
            upd_btn.set_visible(False)
            upd_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_cmd(updates_click_cmd("bottom")),
            )
            upd_btn.connect("button-press-event", self._on_updates_button_press)

            audio_btn = Gtk.Button(label="󰕾 --")
            for cls in ("demiarch-btn", "demiarch-grad-card", "demiarch-bot-right-card"):
                audio_btn.get_style_context().add_class(cls)
            audio_btn.set_tooltip_text(
                "Sound: click for settings, scroll to change the volume"
            )
            audio_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_panel(
                    "sound",
                    [os.path.join(config_home(), "hypr", "sound.sh"), "--anchor", "southeast"],
                ),
            )
            audio_btn.connect("button-press-event", self._on_audio_button_press)

            net_btn = Gtk.Button(label="󰖪 Offline")
            for cls in (
                "demiarch-btn",
                "demiarch-grad-card",
                "demiarch-bot-right-card",
                "demiarch-status-muted",
            ):
                net_btn.get_style_context().add_class(cls)
            net_btn.set_tooltip_text("Click to change the network")
            net_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_panel(
                    "network-manager",
                    [
                        os.path.join(config_home(), "hypr", "network-manager.sh"),
                        "--anchor",
                        "southeast",
                    ],
                ),
            )

            bt_btn = Gtk.Button(label="󰂲 Off")
            for cls in (
                "demiarch-btn",
                "demiarch-grad-card",
                "demiarch-bot-right-card",
                "demiarch-status-muted",
            ):
                bt_btn.get_style_context().add_class(cls)
            bt_btn.set_tooltip_text("Bluetooth: click to pair or connect")
            bt_btn.connect(
                "clicked",
                lambda *_: self._launch_bar_panel(
                    "bluetooth",
                    [os.path.join(config_home(), "hypr", "bluetooth.sh"), "--anchor", "southeast"],
                ),
            )

            notif_btn = Gtk.Button(label=self.swaync_state["label"])
            for cls in ("demiarch-btn", "demiarch-grad-card", "demiarch-bot-right-card"):
                notif_btn.get_style_context().add_class(cls)
            notif_btn.connect("clicked", lambda *_: self._launch_bar_cmd(["swaync-client", "-t", "-sw"]))
            notif_btn.connect("button-press-event", self._on_notif_button_press)

            for w in (tray_box, mode_btn, upd_btn, audio_btn, net_btn, bt_btn, notif_btn):
                right_pill.inner.pack_start(w, False, False, 0)

            root.pack_start(left_pill, False, False, 0)
            root.set_center_widget(center_pill)
            root.pack_end(right_pill, False, False, 0)
            overlay = Gtk.Overlay()
            overlay.add(root)
            drag_da = Gtk.DrawingArea()
            drag_da.set_app_paintable(True)
            drag_da.set_no_show_all(True)
            drag_da.set_visible(False)
            drag_da.connect("draw", lambda _w, cr, bw=win: self._on_drag_overlay_draw(bw, cr))
            overlay.add_overlay(drag_da)
            overlay.set_overlay_pass_through(drag_da, True)
            win.add(overlay)
            win._drag_overlay = drag_da
            win.add_events(Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.FOCUS_CHANGE_MASK)
            win.connect("key-press-event", self._on_bottom_bar_key_press)
            win.connect("focus-out-event", self._on_bottom_bar_focus_out)
            self._wire_bar_pointer(win, "bottom")
            win._pills = (left_pill, center_pill, right_pill)
            for p in win._pills:
                p.connect("size-allocate", lambda _p, _a, w=win: self._schedule_input_shape(w))
            win._monitor = monitor
            win._ws_widgets = {}
            win._card_widgets = {}
            win._new_ws_widget = None
            ws_box.connect("size-allocate", lambda *_a: GLib.idle_add(self._sync_taskbar_geometry))
            # Re-plan card widths when the monitor/bar or the side pills change width (#387).
            for sized in (win, left_pill, right_pill):
                sized.connect(
                    "size-allocate",
                    lambda *_a, w=win: GLib.idle_add(self._on_bottom_bar_width_changed, w),
                )
            win._widgets = {
                "apps_btn": apps_btn,
                "ws_box": ws_box,
                "tray_box": tray_box,
                "mode": mode_btn,
                "updates": upd_btn,
                "audio": audio_btn,
                "network": net_btn,
                "bluetooth": bt_btn,
                "notifications": notif_btn,
            }
            overlay.show_all()
            self._update_bottom_right_card_positions(win)
            _top_vis, bot_vis = compute_bar_visibility(self.hidden, self.cfg)
            if bot_vis:
                win.show()
            return win

        def _on_updates_button_press(self, _widget, event):
            if event.button == 3:
                self._launch_bar_cmd(
                    [
                        os.path.join(config_home(), "waybar", "updates.sh"),
                        "menu",
                        "--anchor",
                        "southeast",
                    ],
                )
                return True
            return False

        def _on_audio_button_press(self, _widget, event):
            if event.button == 3:
                _spawn_detached(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
                GLib.timeout_add(120, self._refresh_audio_once)
                return True
            return False

        def _apply_audio_status(self, audio):
            text = (audio or {}).get("text") or "󰕾 --"
            muted = bool((audio or {}).get("muted", False))
            for _top_w, bot_w in self.windows_by_monitor.pairs():
                if bot_w and hasattr(bot_w, "_widgets"):
                    btn = bot_w._widgets["audio"]
                    btn.set_label(text)
                    ctx = btn.get_style_context()
                    if muted:
                        ctx.add_class("demiarch-status-muted")
                    else:
                        ctx.remove_class("demiarch-status-muted")
                    self._schedule_input_shape(bot_w)
            return GLib.SOURCE_REMOVE

        def _refresh_audio_once(self):
            self._audio_worker.trigger()
            return GLib.SOURCE_REMOVE

        def _on_notif_button_press(self, _widget, event):
            if event.button == 3:
                _spawn_detached(["swaync-client", "-d", "-sw"])
                return True
            return False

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
            if self.windows_by_monitor.contains(monitor):
                return
            top_w = self._build_top_bar(monitor)
            bot_w = self._build_bottom_bar(monitor)
            self.windows_by_monitor.attach(monitor, top_w, bot_w)
            self._refresh_top_left()
            self._rebuild_workspaces()
            self._rebuild_tray()
            self._sync_auto_hide_mode()

        def _detach_monitor(self, monitor):
            for _mon, top_w, bot_w in list(self.windows_by_monitor.items()):
                if _mon is monitor:
                    for w in (top_w, bot_w):
                        trigger = getattr(w, "_trigger", None) if w is not None else None
                        if trigger is not None:
                            trigger.destroy()
                            w._trigger = None
            self.windows_by_monitor.detach(monitor)

        def _monitor_name(self, monitor):
            return resolve_monitor_name(monitor, self.hypr.monitors, self.hypr.focused_monitor)

        def _refresh_pill_margins(self):
            # Edge pills are built once, so their content margins must follow a changed
            # border_size (Hyprland general:border_size or bar.json) on reload.
            for top_w, bot_w in self.windows_by_monitor.pairs():
                for w in (top_w, bot_w):
                    for pill in getattr(w, "_pills", ()) or ():
                        apply_pill_content_margins(pill, self.cfg)

        def _replan_taskbar_card_widths(self):
            """Re-plan taskbar card widths after workspace-pill padding/chrome changes (#479)."""
            if self.drag.active and self.drag.dragging:
                # Keep card geometry stable mid-drag; the deferred rebuild re-plans afterwards.
                self._pending_ws_rebuild = True
                return
            for _top_w, bot_w in self.windows_by_monitor.pairs():
                if bot_w is not None:
                    self._apply_taskbar_card_widths(bot_w)

        def _queue_redraw_all(self):
            for top_w, bot_w in self.windows_by_monitor.pairs():
                for w in (top_w, bot_w):
                    if w is not None and w.get_visible():
                        w.queue_draw()

        def _refresh_clock(self):
            date_txt, time_txt = format_clock_cards()
            for top_w, _bot_w in self.windows_by_monitor.pairs():
                if top_w and hasattr(top_w, "_widgets"):
                    date_btn = top_w._widgets["date"]
                    time_btn = top_w._widgets["time"]
                    changed = (
                        date_btn.get_label() != date_txt or time_btn.get_label() != time_txt
                    )
                    date_btn.set_label(date_txt)
                    time_btn.set_label(time_txt)
                    if changed and top_w.get_visible():
                        self._schedule_input_shape(top_w)
            return GLib.SOURCE_CONTINUE

        @staticmethod
        def _update_card_position_classes(visible_widgets):
            """Tag visible cards in a pill with first/last/single classes for concentric corners."""
            pos_classes = ("card-pos-single", "card-pos-first", "card-pos-mid", "card-pos-last")
            n = len(visible_widgets)
            for idx, widget in enumerate(visible_widgets):
                ctx = widget.get_style_context()
                for c in pos_classes:
                    ctx.remove_class(c)
                if n == 1:
                    ctx.add_class("card-pos-single")
                elif idx == 0:
                    ctx.add_class("card-pos-first")
                elif idx == n - 1:
                    ctx.add_class("card-pos-last")
                else:
                    ctx.add_class("card-pos-mid")

        def _update_bottom_right_card_positions(self, bot_w):
            if not (bot_w and hasattr(bot_w, "_widgets")):
                return
            w = bot_w._widgets
            ordered = [
                w["tray_box"],
                w["mode"],
                w["updates"],
                w["audio"],
                w["network"],
                w["bluetooth"],
                w["notifications"],
            ]
            visible = [wdg for wdg in ordered if wdg.get_visible()]
            self._update_card_position_classes(visible)

        def _refresh_top_left(self):
            slot = read_appmenu_slot("title")
            title = slot.get("text") or truncate_title(self.hypr.active_window_title, MAX_TITLE_LEN)
            appmenu_slots = []
            for idx in range(MAX_APPMENU_SLOTS):
                sdata = read_appmenu_slot(idx)
                text = (sdata.get("text") or "").strip()
                if text:
                    appmenu_slots.append((idx, text, sdata.get("tooltip") or ""))
            appmenu_py = os.path.join(config_home(), "waybar", "appmenu.py")
            for top_w, _bot_w in self.windows_by_monitor.pairs():
                if not (top_w and hasattr(top_w, "_widgets")):
                    continue
                title_box = top_w._widgets["title_box"]
                self._set_title_pill(top_w, title)
                menu_box = top_w._widgets["menu_box"]
                for child in list(menu_box.get_children()):
                    menu_box.remove(child)
                menu_btns = []
                for idx, text, tip in appmenu_slots:
                    btn = Gtk.Button(label=text)
                    btn.get_style_context().add_class("demiarch-btn")
                    btn.get_style_context().add_class("demiarch-grad-card")
                    btn.get_style_context().add_class("demiarch-top-left-card")
                    btn.get_style_context().add_class("demiarch-appmenu-btn")
                    if tip:
                        btn.set_tooltip_text(tip)
                    btn.connect(
                        "clicked",
                        lambda _b, slot_i=idx: _spawn_detached(
                            ["python3", appmenu_py, "popup", str(slot_i)]
                        ),
                    )
                    btn.show()
                    menu_box.pack_start(btn, False, False, 0)
                    menu_btns.append(btn)
                menu_box.set_visible(bool(appmenu_slots))
                visible_top_left = [top_w._widgets["settings"]]
                # A card collapsing to an empty title stays visible until it finishes (#494).
                if title_box.get_visible():
                    visible_top_left.append(title_box)
                visible_top_left.extend(menu_btns)
                self._update_card_position_classes(visible_top_left)
                if top_w.get_visible():
                    self._schedule_input_shape(top_w)

        @staticmethod
        def _title_pill_floor(pill):
            """Narrowest width the title card can take without negative content (#494).

            Below its horizontal padding plus border GTK warns about a negative content
            width, so a collapse to an empty title stops here and then hides the card.
            """
            try:
                ctx = pill.get_style_context()
                state = ctx.get_state()
                pad = ctx.get_padding(state)
                border = ctx.get_border(state)
                floor = pad.left + pad.right + border.left + border.right
            except Exception:
                floor = 20
            return float(max(1, floor))

        def _title_pill_natural_width(self, pill):
            """Settled width of the title card for its current label text."""
            label = pill._title_label
            saved_anim = pill.anim_width
            saved_ellipsize = label.get_ellipsize()
            pill.anim_width = None
            label.set_ellipsize(3)
            try:
                _minimum, natural = pill.get_preferred_width()
            finally:
                label.set_ellipsize(saved_ellipsize)
                pill.anim_width = saved_anim
            return float(natural)

        def _apply_title_pill_width(self, pill, width):
            floor = self._title_pill_floor(pill)
            pill.anim_width = max(floor, float(width))
            pill._title_label.set_ellipsize(0)
            pill.queue_resize()

        def _stop_title_pill_timer(self, pill):
            timer_id = getattr(pill, "_title_anim_timer", 0)
            if timer_id:
                try:
                    GLib.source_remove(timer_id)
                except Exception:
                    pass
            pill._title_anim_timer = 0

        def _ensure_title_pill_timer(self, pill):
            if not getattr(pill, "_title_anim_timer", 0):
                pill._title_anim_last_ts = time.monotonic()
                pill._title_anim_timer = GLib.timeout_add(
                    TITLE_PILL_ANIM_FRAME_MS, self._tick_title_pill, pill
                )

        def _settle_title_pill(self, pill):
            """Finish the title card at its target: natural width, or hidden when empty."""
            label = pill._title_label
            pill.anim_width = None
            label.set_ellipsize(3)
            if getattr(pill, "_title_target_empty", False):
                pill.set_visible(False)
                label.set_text("")
                if pill._title_anim.initialized:
                    pill._title_anim.snap_to(0.0)
                self._refresh_title_card_positions(pill)
            else:
                pill.queue_resize()

        def _tick_title_pill(self, pill):
            anim = pill._title_anim
            now = time.monotonic()
            dt = max(0.001, min(0.1, now - pill._title_anim_last_ts))
            pill._title_anim_last_ts = now
            if anim.step(dt):
                self._apply_title_pill_width(pill, anim.current)
                return GLib.SOURCE_CONTINUE
            pill._title_anim_timer = 0
            self._settle_title_pill(pill)
            return GLib.SOURCE_REMOVE

        def _refresh_title_card_positions(self, pill):
            top_w = getattr(pill, "_title_top_w", None)
            if top_w is None or not hasattr(top_w, "_widgets"):
                return
            menu_box = top_w._widgets["menu_box"]
            visible = [top_w._widgets["settings"]]
            if pill.get_visible():
                visible.append(pill)
            if menu_box.get_visible():
                visible.extend(menu_box.get_children())
            self._update_card_position_classes(visible)
            if top_w.get_visible():
                self._schedule_input_shape(top_w)

        def _set_title_pill(self, top_w, title):
            """Show title in the active window title card, animating its width (#494)."""
            pill = top_w._widgets["title_box"]
            label = top_w._widgets["title"]
            title = title or ""
            if not hasattr(pill, "_title_anim"):
                pill._title_anim = TitlePillWidthAnim()
                pill._title_anim_timer = 0
                pill._title_text = None
                pill._title_target_empty = True
            pill._title_top_w = top_w
            anim = pill._title_anim
            first = not anim.initialized
            if not first and pill._title_text == title:
                return
            previous = pill._title_text
            pill._title_text = title
            animate = (not first) and title_pill_animations_enabled()
            floor = self._title_pill_floor(pill)

            if title:
                label.set_text(title)
                was_hidden = not pill.get_visible()
                pill._title_target_empty = False
                pill.set_no_show_all(True)
                pill.show()
                pill._title_clip.show()
                label.show()
                target = self._title_pill_natural_width(pill)
                if not animate:
                    self._stop_title_pill_timer(pill)
                    anim.snap_to(target)
                    self._settle_title_pill(pill)
                    return
                if (was_hidden or not previous) and not anim.running:
                    anim.snap_to(floor)
                if anim.set_target(target, animate=True):
                    self._apply_title_pill_width(pill, anim.current)
                    self._ensure_title_pill_timer(pill)
                else:
                    self._stop_title_pill_timer(pill)
                    self._settle_title_pill(pill)
                return

            # Empty title: collapse to the padding floor, then hide.
            if first or not pill.get_visible() or not animate:
                self._stop_title_pill_timer(pill)
                pill._title_target_empty = True
                if not first:
                    anim.snap_to(0.0)
                # An empty first refresh leaves the card uninitialized, so the first
                # title (often delivered by the initial Hyprland snapshot) appears
                # at its full width instead of expanding from hidden (#494).
                self._settle_title_pill(pill)
                return
            pill._title_target_empty = True
            if anim.set_target(floor, animate=True):
                self._apply_title_pill_width(pill, anim.current)
                self._ensure_title_pill_timer(pill)
            else:
                self._stop_title_pill_timer(pill)
                self._settle_title_pill(pill)

        def _resolve_app_icon_pixbuf(self, app_class, size=16):
            theme = Gtk.IconTheme.get_default()
            if not theme:
                return None
            raw = (app_class or "").strip()
            candidates = []
            if raw:
                candidates.extend([raw, raw.lower(), raw.split(".")[-1].lower()])
            candidates.append("application-x-executable")
            for name in candidates:
                if not name:
                    continue
                try:
                    if theme.has_icon(name):
                        return theme.load_icon(name, size, Gtk.IconLookupFlags.FORCE_SIZE)
                except GLib.Error:
                    continue
            return None

        def _window_rect_for_widget(self, win, widget):
            if win is None or widget is None or not widget.get_visible():
                return None
            coords = widget.translate_coordinates(win, 0, 0)
            if coords is None:
                return None
            alloc = widget.get_allocation()
            return (coords[0], coords[1], alloc.width, alloc.height)

        def _screen_rect_for_widget(self, win, widget):
            local = self._window_rect_for_widget(win, widget)
            if local is None:
                return None
            mon = getattr(win, "_monitor", None)
            if mon is not None and hasattr(mon, "get_geometry"):
                geo = mon.get_geometry()
                ox = geo.x
                oy = geo.y + geo.height - int(self.cfg["bar_height"])
            else:
                ox, oy = 0, 0
            return (ox + local[0], oy + local[1], local[2], local[3])

        def _clear_drag_visuals(self, bw, clear_ghost=False):
            if bw is None:
                return
            if getattr(bw, "_new_ws_widget", None) is not None:
                bw._new_ws_widget.set_visible(False)
                bw._new_ws_widget.get_style_context().remove_class("hover")
            for wdg in getattr(bw, "_ws_widgets", {}).values():
                ctx = wdg.get_style_context()
                if ctx.has_class("drag-hover"):
                    ctx.remove_class("drag-hover")
                    wdg.queue_draw()
            if clear_ghost:
                for _wid, card_ev in getattr(bw, "_card_widgets", {}).values():
                    child = card_ev.get_child() if hasattr(card_ev, "get_child") else None
                    if child is not None:
                        child.get_style_context().remove_class("drag-source-ghost")

        def _set_source_card_ghost(self, bw, addr, ghost):
            if bw is None or not addr:
                return
            entry = getattr(bw, "_card_widgets", {}).get(addr)
            if not entry:
                return
            _wid, card_ev = entry
            child = card_ev.get_child() if hasattr(card_ev, "get_child") else None
            if child is None:
                return
            ctx = child.get_style_context()
            if ghost:
                ctx.add_class("drag-source-ghost")
            else:
                ctx.remove_class("drag-source-ghost")

        def _on_drag_overlay_draw(self, bw, cr):
            if bw is not self._drag_anim_win or not self.drag_anim.is_active:
                return False
            _draw_held_drag_card(
                cr, self.drag_anim, self.cfg, self.palette, self.border_angle_deg
            )
            return False

        def _ensure_drag_anim_timer(self, bw):
            self._drag_anim_win = bw
            overlay = getattr(bw, "_drag_overlay", None)
            if overlay is not None:
                overlay.set_visible(True)
                overlay.queue_draw()
            self._drag_anim_last_ts = time.monotonic()
            if not self._drag_anim_timer_id:
                self._drag_anim_timer_id = GLib.timeout_add(16, self._tick_drag_anim)

        def _tick_drag_anim(self):
            now = time.monotonic()
            dt = max(0.001, min(0.05, now - self._drag_anim_last_ts))
            self._drag_anim_last_ts = now
            still_running = self.drag_anim.step(dt)
            bw = self._drag_anim_win
            overlay = getattr(bw, "_drag_overlay", None) if bw is not None else None
            if still_running:
                if overlay is not None:
                    overlay.queue_draw()
                return GLib.SOURCE_CONTINUE
            self._finish_drag_animation(bw)
            return GLib.SOURCE_REMOVE

        def _finish_drag_animation(self, bw=None):
            if self._drag_anim_timer_id:
                try:
                    GLib.source_remove(self._drag_anim_timer_id)
                except Exception:
                    pass
                self._drag_anim_timer_id = 0
            target_bw = bw if bw is not None else self._drag_anim_win
            self.drag_anim.reset()
            self._drag_meta = None
            if target_bw is not None:
                self._clear_drag_visuals(target_bw, clear_ghost=True)
                overlay = getattr(target_bw, "_drag_overlay", None)
                if overlay is not None:
                    overlay.set_visible(False)
                    overlay.queue_draw()
            self._drag_anim_win = None
            if self._pending_ws_rebuild:
                self._pending_ws_rebuild = False
                self._rebuild_workspaces()

        def _cancel_active_drag(self, bw, animate=True):
            was_dragging = self.drag.active and self.drag.dragging
            self.drag.cancel()
            self._drag_meta = None
            self._clear_drag_visuals(bw, clear_ghost=(not animate or not was_dragging))
            if animate and was_dragging and self.drag_anim.is_active:
                self.drag_anim.begin_cancel()
                self._ensure_drag_anim_timer(bw)
            else:
                self._finish_drag_animation(bw)

        def _on_bottom_bar_key_press(self, bw, event):
            if event.keyval == Gdk.KEY_Escape and self.drag.active:
                self._cancel_active_drag(bw, animate=True)
                return True
            return False

        def _on_bottom_bar_focus_out(self, bw, _event):
            if self.drag.active and self.drag.dragging:
                self._cancel_active_drag(bw, animate=True)
            return False

        def _resolve_drop_target_rect(self, bw, ws_rects, card_rects, new_rect):
            if self.drag.hover_new_workspace and new_rect is not None:
                return new_rect
            if self.drag.hover_workspace is not None:
                return ws_rects.get(self.drag.hover_workspace)
            if self.drag.hover_swap_direction in ("l", "r") and self.drag.hover_swap_address:
                return card_rects.get(self.drag.hover_swap_address)
            return None

        def _sync_taskbar_geometry(self):
            self.geom.windows.clear()
            self.geom.workspaces.clear()
            for _mon, _top_w, bot_w in self.windows_by_monitor.items():
                if bot_w is None or not bot_w.get_realized():
                    continue
                mon_name = self._monitor_name(getattr(bot_w, "_monitor", None))
                for ws_id, ws_widget in getattr(bot_w, "_ws_widgets", {}).items():
                    rect = self._screen_rect_for_widget(bot_w, ws_widget)
                    if rect:
                        self.geom.set_workspace_rect(
                            ws_id, rect[0], rect[1], rect[2], rect[3], monitor=mon_name
                        )
                for addr, (ws_id, card_widget) in getattr(bot_w, "_card_widgets", {}).items():
                    rect = self._screen_rect_for_widget(bot_w, card_widget)
                    if rect:
                        self.geom.set_window_rect(
                            addr, rect[0], rect[1], rect[2], rect[3], monitor=mon_name, workspace=ws_id
                        )
            try:
                self.geom.save()
            except OSError:
                pass
            return GLib.SOURCE_REMOVE

        def _configure_preview_window(self, pw):
            pw.set_decorated(False)
            pw.get_style_context().add_class("demiarch-preview-window")
            use_layer_shell = False
            try:
                if hasattr(GtkLayerShell, "is_supported") and GtkLayerShell.is_supported():
                    GtkLayerShell.init_for_window(pw)
                    GtkLayerShell.set_layer(pw, GtkLayerShell.Layer.OVERLAY)
                    GtkLayerShell.set_namespace(pw, "demiarch-bar-preview")
                    GtkLayerShell.set_keyboard_mode(pw, GtkLayerShell.KeyboardMode.NONE)
                    GtkLayerShell.set_exclusive_zone(pw, -1)
                    GtkLayerShell.set_anchor(pw, GtkLayerShell.Edge.BOTTOM, True)
                    GtkLayerShell.set_anchor(pw, GtkLayerShell.Edge.LEFT, True)
                    use_layer_shell = True
            except Exception:
                use_layer_shell = False
            if not use_layer_shell:
                pw.set_type_hint(Gdk.WindowTypeHint.TOOLTIP)
            pw._use_layer_shell = use_layer_shell

        def _show_hover_preview(self, client, bot_w, card_widget):
            if not self.cfg.get("hover_previews", True) or self.hidden:
                return
            if self._preview_hide_id:
                GLib.source_remove(self._preview_hide_id)
                self._preview_hide_id = 0
            if self._preview_win is None:
                pw = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
                self._configure_preview_window(pw)
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                box.get_style_context().add_class("demiarch-preview-box")
                t_lbl = Gtk.Label(xalign=0.0)
                t_lbl.get_style_context().add_class("demiarch-preview-title")
                m_lbl = Gtk.Label(xalign=0.0)
                m_lbl.get_style_context().add_class("demiarch-preview-meta")
                box.pack_start(t_lbl, False, False, 0)
                box.pack_start(m_lbl, False, False, 0)
                pw.add(box)
                pw._title_lbl = t_lbl
                pw._meta_lbl = m_lbl
                self._preview_win = pw
            title = (client.get("title") or client.get("class") or "Window").strip()
            cls = (client.get("class") or "").strip()
            ws_id = (client.get("workspace") or {}).get("id", "")
            status = "minimized" if is_window_minimized(client) else f"workspace {ws_id}"
            mon = getattr(bot_w, "_monitor", None)
            mon_x, mon_y, mon_w = 0, 0, 1920
            if mon is not None and hasattr(mon, "get_geometry"):
                try:
                    geo = mon.get_geometry()
                    mon_x, mon_y = int(geo.x), int(geo.y)
                    mon_w = int(geo.width) or 1920
                except Exception:
                    mon_x, mon_y, mon_w = 0, 0, 1920
            # Full title, wrapped within the card width instead of ellipsized (#472).
            fit_preview_title_label(
                self._preview_win._title_lbl, title, preview_title_width_cap(mon_w)
            )
            self._preview_win._meta_lbl.set_text(f"{cls} · {status}" if cls else status)
            self._preview_address = str(client.get("address") or "") or None
            self._preview_bar = bot_w
            # The preview window is reused; let it shrink again after a long title.
            self._preview_win.resize(1, 1)
            local_rect = self._window_rect_for_widget(bot_w, card_widget)
            if getattr(self._preview_win, "_use_layer_shell", False):
                if mon is not None:
                    GtkLayerShell.set_monitor(self._preview_win, mon)
                _min_req, nat_req = self._preview_win.get_preferred_size()
                pw_w = max(nat_req.width, 120)
                if local_rect:
                    margin_left, margin_bottom = compute_preview_position(
                        local_rect[0], local_rect[2], pw_w, mon_w, int(self.cfg["bar_height"]), gap=8
                    )
                    GtkLayerShell.set_margin(self._preview_win, GtkLayerShell.Edge.LEFT, margin_left)
                    GtkLayerShell.set_margin(self._preview_win, GtkLayerShell.Edge.BOTTOM, margin_bottom)
                self._preview_win.show_all()
            else:
                rect = self._screen_rect_for_widget(bot_w, card_widget)
                self._preview_win.show_all()
                if rect:
                    _min_req, nat_req = self._preview_win.get_preferred_size()
                    pw_w = max(nat_req.width, 120)
                    pw_h = max(1, nat_req.height)
                    px, py = clamp_preview_origin(
                        rect[0], rect[1], rect[2], pw_w, pw_h, mon_x, mon_y, mon_w, gap=8
                    )
                    self._preview_win.move(px, py)

        def _schedule_hide_hover_preview(self):
            if self._preview_hide_id:
                GLib.source_remove(self._preview_hide_id)
            self._preview_hide_id = GLib.timeout_add(150, self._hide_hover_preview)

        def _hide_hover_preview(self):
            self._preview_hide_id = 0
            self._preview_address = None
            self._preview_bar = None
            if self._preview_win is not None:
                self._preview_win.hide()
            return GLib.SOURCE_REMOVE

        def _dismiss_stale_hover_preview(self):
            """Hide the hover preview if its window closed or the screensaver is up (#592)."""
            preview = self._preview_win
            if preview is None or not preview.get_visible():
                return
            if hover_preview_should_hide(getattr(self, "_preview_address", None), self.hypr.clients):
                if self._preview_hide_id:
                    GLib.source_remove(self._preview_hide_id)
                    self._preview_hide_id = 0
                self._hide_hover_preview()

        @staticmethod
        def _widget_natural_width(widget):
            if widget is None:
                return 0
            try:
                _minimum, natural = widget.get_preferred_width()
            except Exception:
                natural = 0
            alloc = widget.get_allocation().width if widget.get_realized() else 0
            return max(int(natural or 0), int(alloc or 0) if alloc > 1 else 0)

        def _bottom_bar_width(self, bot_w, mon):
            width = 0
            if bot_w is not None and bot_w.get_realized():
                width = int(bot_w.get_allocation().width)
            if width <= 1 and mon is not None and hasattr(mon, "get_geometry"):
                try:
                    width = int(mon.get_geometry().width)
                except Exception:
                    width = 0
            return width if width > 1 else 1920

        def _apply_taskbar_card_widths(self, bot_w):
            """Size taskbar card labels from available bar space and card count (#387)."""
            groups = getattr(bot_w, "_taskbar_cards", None)
            if groups is None:
                return
            pills = getattr(bot_w, "_pills", None) or (None, None, None)
            left_w = self._widget_natural_width(pills[0])
            right_w = self._widget_natural_width(pills[2])
            mon_w = self._bottom_bar_width(bot_w, getattr(bot_w, "_monitor", None))
            measured = []
            for ws_cards in groups:
                row = []
                for rec in ws_cards:
                    # Natural label width ignores any cap applied earlier.
                    cap = rec["cap"]
                    prev = cap._cap
                    cap._cap = None
                    # A label hidden by an earlier icon-only pass reports 0; measure it shown.
                    rec["label"].set_no_show_all(False)
                    cap.set_no_show_all(False)
                    rec["label"].set_visible(True)
                    cap.set_visible(True)
                    _mn, label_nat = rec["label"].get_preferred_width()
                    cap._cap = prev
                    chrome = TASKBAR_CARD_PAD_PX
                    if rec["has_icon"]:
                        chrome += TASKBAR_CARD_ICON_PX + TASKBAR_CARD_ICON_GAP_PX
                    row.append((chrome + float(label_nat), bool(rec["has_icon"]), chrome))
                measured.append(row)
            plan = compute_taskbar_card_layout(
                [[(nat, icon) for nat, icon, _ch in row] for row in measured],
                mon_w,
                left_width=left_w,
                right_width=right_w,
                cfg=getattr(self, "cfg", None),
            )
            for gi_, (row, plan_row) in enumerate(zip(groups, plan)):
                for rec, (_nat, has_icon, chrome), (budget, icon_only) in zip(
                    row, measured[gi_], plan_row
                ):
                    if icon_only and has_icon:
                        # no_show_all keeps them hidden when the bar is shown again (show_all).
                        rec["cap"].set_no_show_all(True)
                        rec["label"].set_no_show_all(True)
                        rec["cap"].set_visible(False)
                        rec["label"].set_visible(False)
                        continue
                    rec["label"].set_no_show_all(False)
                    rec["cap"].set_no_show_all(False)
                    rec["label"].set_visible(True)
                    rec["cap"].set_visible(True)
                    label_cap = max(TASKBAR_CARD_MIN_LABEL_PX, float(budget) - chrome)
                    if float(budget) >= _nat - 0.5:
                        rec["cap"].set_cap(None)
                    else:
                        rec["cap"].set_cap(label_cap)
            bot_w._taskbar_width_sig = (mon_w, left_w, right_w)

        def _on_bottom_bar_width_changed(self, bot_w):
            groups = getattr(bot_w, "_taskbar_cards", None)
            if groups is None:
                return False
            if self.drag.active and self.drag.dragging:
                # Keep card geometry stable mid-drag; re-plan once the drag finishes.
                self._pending_ws_rebuild = True
                return False
            pills = getattr(bot_w, "_pills", None) or (None, None, None)
            sig = (
                self._bottom_bar_width(bot_w, getattr(bot_w, "_monitor", None)),
                self._widget_natural_width(pills[0]),
                self._widget_natural_width(pills[2]),
            )
            if sig != getattr(bot_w, "_taskbar_width_sig", None):
                self._apply_taskbar_card_widths(bot_w)
                GLib.idle_add(self._sync_taskbar_geometry)
            return False

        def _rebuild_workspaces(self):
            if self.drag.active and self.drag.dragging:
                self._pending_ws_rebuild = True
                return
            self._dismiss_stale_hover_preview()
            remembered = read_minimized_origins()
            active_mon_count = len(self.windows_by_monitor)
            for mon, _top_w, bot_w in self.windows_by_monitor.items():
                if not (bot_w and hasattr(bot_w, "_widgets")):
                    continue
                mon_name = self._monitor_name(mon)
                active_ws = self.hypr.active_workspace_by_monitor.get(mon_name, 1)
                mon_clients = filter_clients_for_monitor(
                    self.hypr.clients,
                    mon_name,
                    self.hypr.monitors,
                    active_monitor_count=active_mon_count,
                )
                grouped = group_clients_by_workspace(
                    mon_clients,
                    workspace_count=self.hypr.workspace_count,
                    spatial=bool(self.cfg.get("spatial_taskbar_order", True)),
                    remembered_workspaces=remembered,
                    default_minimized_workspace=active_ws,
                )
                ws_box = bot_w._widgets["ws_box"]
                for child in list(ws_box.get_children()):
                    ws_box.remove(child)
                bot_w._ws_widgets = {}
                bot_w._card_widgets = {}
                taskbar_sh = os.path.join(config_home(), "waybar", "taskbar.sh")

                mon_w = self._bottom_bar_width(bot_w, mon)
                ws_items = list(grouped.items())
                # Per workspace pill: built card records, filled below and sized after show_all.
                built_cards = []

                for ws_index, (ws_id, ws_clients) in enumerate(ws_items):
                    tr = self.transitions_by_ws.setdefault(ws_id, TaskbarTransitionState())
                    tr.sync([str(c.get("address")) for c in ws_clients])

                    ws_group = WorkspacePill(
                        self, ws_id, ws_index, len(ws_items), active=(ws_id == active_ws)
                    )
                    ws_is_active = ws_id == active_ws
                    ws_is_first = ws_index == 0
                    ws_is_last = ws_index == len(ws_items) - 1
                    tl_outer_cls = "ws-card-tl-big" if (ws_is_active or ws_is_first) else "ws-card-tl-ws"
                    tr_outer_cls = "ws-card-tr-big" if (ws_is_active or ws_is_last) else "ws-card-tr-ws"

                    ws_cards = []
                    built_cards.append(ws_cards)

                    # Match Waybar: show the workspace number button only on empty workspaces.
                    if not ws_clients:
                        ws_btn = Gtk.Button(label=str(ws_id))
                        ws_btn.get_style_context().add_class("demiarch-btn")
                        ws_btn.get_style_context().add_class("demiarch-ws-num")
                        ws_btn.get_style_context().add_class(tl_outer_cls)
                        ws_btn.get_style_context().add_class(tr_outer_cls)
                        if ws_is_active:
                            ws_btn.get_style_context().add_class("active")
                        ws_btn.connect(
                            "clicked",
                            lambda _b, wid=ws_id: hyprctl_dispatch(workspace_focus_expr(wid)),
                        )
                        ws_group.pack_item(ws_btn)

                    n_ws_clients = len(ws_clients)
                    for c_idx, client in enumerate(ws_clients):
                        addr = str(client.get("address") or "")
                        card_ev = Gtk.EventBox()
                        card_ev.set_visible_window(False)
                        # Taskbar cards are click targets: show the pointer cursor (#533).
                        dg_cursor = _import_demiarch_gtk()
                        if dg_cursor is not None and hasattr(dg_cursor, "set_pointer_cursor"):
                            dg_cursor.set_pointer_cursor(card_ev)
                        card_ev.add_events(
                            Gdk.EventMask.BUTTON_PRESS_MASK
                            | Gdk.EventMask.BUTTON_RELEASE_MASK
                            | Gdk.EventMask.POINTER_MOTION_MASK
                            | Gdk.EventMask.ENTER_NOTIFY_MASK
                            | Gdk.EventMask.LEAVE_NOTIFY_MASK
                        )
                        card_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                        card_ctx = card_box.get_style_context()
                        card_ctx.add_class("demiarch-card")
                        card_ctx.add_class(tl_outer_cls if c_idx == 0 else "ws-card-tl-mid")
                        card_ctx.add_class(
                            tr_outer_cls if c_idx == n_ws_clients - 1 else "ws-card-tr-mid"
                        )
                        if addr == self.hypr.active_window_address:
                            card_ctx.add_class("active")
                        if is_window_minimized(client):
                            card_ctx.add_class("minimized")
                        if addr in self.hypr.urgent_addresses:
                            card_ctx.add_class("urgent")
                        if (
                            self.drag_anim.phase == "canceling"
                            and self.drag_anim.address == addr
                        ):
                            card_ctx.add_class("drag-source-ghost")

                        app_cls = client.get("class") or client.get("initialClass") or ""
                        pixbuf = self._resolve_app_icon_pixbuf(app_cls, 16)
                        if pixbuf is not None:
                            card_box.pack_start(Gtk.Image.new_from_pixbuf(pixbuf), False, False, 0)
                        # Browser titles are shortened (#449); the hover preview keeps the full
                        # title. _apply_taskbar_card_widths caps the label in pixels.
                        card_label_text = format_taskbar_title(
                            client.get("title") or client.get("class") or addr, app_cls
                        ) or (client.get("class") or addr)
                        lbl = Gtk.Label(label=card_label_text)
                        lbl.set_ellipsize(3)
                        lbl_cap = TaskbarLabelCap(lbl)
                        card_box.pack_start(lbl_cap, False, False, 0)
                        card_ev.add(card_box)
                        ws_cards.append(
                            {
                                "box": card_box,
                                "cap": lbl_cap,
                                "label": lbl,
                                "has_icon": pixbuf is not None,
                            }
                        )

                        card_meta = {
                            "label": card_label_text,
                            "icon_class": app_cls,
                            "pixbuf": pixbuf,
                            "active_window": addr == self.hypr.active_window_address,
                            "minimized": is_window_minimized(client),
                            "urgent": addr in self.hypr.urgent_addresses,
                        }

                        def _event_to_win(widget, ev, bw=bot_w):
                            coords = widget.translate_coordinates(bw, int(ev.x), int(ev.y))
                            if coords is not None:
                                return (float(coords[0]), float(coords[1]))
                            return (float(ev.x), float(ev.y))

                        def _on_press(widget, ev, a=addr, wid=ws_id, bw=bot_w, meta=card_meta):
                            self._hide_hover_preview()
                            if ev.button == 1 and self.cfg.get("chrome_dnd", True):
                                if self.drag_anim.is_active:
                                    self._finish_drag_animation(bw)
                                lx, ly = _event_to_win(widget, ev, bw)
                                self.drag.begin(a, wid, lx, ly)
                                self._drag_meta = meta
                            return True

                        def _on_motion(widget, ev, bw=bot_w):
                            if not self.drag.active:
                                return False
                            was_dragging = self.drag.dragging
                            lx, ly = _event_to_win(widget, ev, bw)
                            ws_rects = {
                                wid: self._window_rect_for_widget(bw, wdg)
                                for wid, wdg in bw._ws_widgets.items()
                            }
                            ws_rects = {k: v for k, v in ws_rects.items() if v}
                            card_rects = {
                                a: self._window_rect_for_widget(bw, c_wdg)
                                for a, (_wid, c_wdg) in bw._card_widgets.items()
                            }
                            card_rects = {k: v for k, v in card_rects.items() if v}
                            new_rect = self._window_rect_for_widget(bw, bw._new_ws_widget)
                            self.drag.update(lx, ly, ws_rects, card_rects, new_rect)
                            if self.drag.dragging:
                                if not was_dragging:
                                    origin_rect = card_rects.get(self.drag.address) or (
                                        lx - 60.0,
                                        max(2.0, ly - 11.0),
                                        120.0,
                                        22.0,
                                    )
                                    bw_alloc = bw.get_allocation()
                                    meta = self._drag_meta or {}
                                    self.drag_anim.start_drag(
                                        self.drag.address,
                                        self.drag.source_workspace,
                                        origin_rect,
                                        lx,
                                        ly,
                                        max(1.0, float(bw_alloc.width)),
                                        max(1.0, float(bw_alloc.height)),
                                        label=meta.get("label", ""),
                                        icon_class=meta.get("icon_class", ""),
                                        pixbuf=meta.get("pixbuf"),
                                        active_window=meta.get("active_window", False),
                                        minimized=meta.get("minimized", False),
                                        urgent=meta.get("urgent", False),
                                        press_x=self.drag.start_x,
                                        press_y=self.drag.start_y,
                                    )
                                    self._set_source_card_ghost(bw, self.drag.address, True)
                                    self._ensure_drag_anim_timer(bw)
                                swap_rect = (
                                    card_rects.get(self.drag.hover_swap_address)
                                    if self.drag.hover_swap_address
                                    else None
                                )
                                self.drag_anim.update_pointer(
                                    lx,
                                    ly,
                                    hover_workspace=self.drag.hover_workspace,
                                    hover_new_workspace=self.drag.hover_new_workspace,
                                    hover_swap_direction=self.drag.hover_swap_direction,
                                    insertion_rect=swap_rect,
                                )
                            if bw._new_ws_widget is not None:
                                bw._new_ws_widget.set_visible(self.drag.dragging)
                                ctx = bw._new_ws_widget.get_style_context()
                                if self.drag.hover_new_workspace:
                                    ctx.add_class("hover")
                                else:
                                    ctx.remove_class("hover")
                            for wid, wdg in bw._ws_widgets.items():
                                ctx = wdg.get_style_context()
                                had_hover = ctx.has_class("drag-hover")
                                want_hover = self.drag.hover_workspace == wid
                                if want_hover and not had_hover:
                                    ctx.add_class("drag-hover")
                                    wdg.queue_draw()
                                elif not want_hover and had_hover:
                                    ctx.remove_class("drag-hover")
                                    wdg.queue_draw()
                            return True

                        def _on_release(
                            _w,
                            ev,
                            a=addr,
                            bw=bot_w,
                            sh=taskbar_sh,
                            mname=mon_name,
                            fallback_active=active_ws,
                        ):
                            was_dragging = self.drag.active and self.drag.dragging
                            if was_dragging:
                                ws_rects = {
                                    wid: self._window_rect_for_widget(bw, wdg)
                                    for wid, wdg in bw._ws_widgets.items()
                                }
                                ws_rects = {k: v for k, v in ws_rects.items() if v}
                                card_rects = {
                                    ca: self._window_rect_for_widget(bw, c_wdg)
                                    for ca, (_wid, c_wdg) in bw._card_widgets.items()
                                }
                                card_rects = {k: v for k, v in card_rects.items() if v}
                                new_rect = self._window_rect_for_widget(bw, bw._new_ws_widget)
                                target_rect = self._resolve_drop_target_rect(
                                    bw, ws_rects, card_rects, new_rect
                                )
                                src_ws = self.drag.source_workspace
                                src_count = sum(
                                    1
                                    for _ca, (c_wid, _cw) in bw._card_widgets.items()
                                    if c_wid == src_ws
                                )
                                cur_active_ws = self.hypr.active_workspace_by_monitor.get(
                                    mname, fallback_active
                                )
                                follow_mode = self.cfg.get(
                                    "follow_dragged_window", FOLLOW_DRAGGED_WINDOW_DEFAULT
                                )
                                action = self.drag.finish(
                                    list(bw._ws_widgets.keys()),
                                    follow_mode=follow_mode,
                                    source_window_count=src_count,
                                    active_workspace=cur_active_ws,
                                )
                                self._drag_meta = None
                                self._clear_drag_visuals(bw)
                                for cmd in action.hyprctl_commands():
                                    hyprctl_dispatch(cmd[0], cmd[1] if len(cmd) > 1 else "")
                                if action.kind != "none":
                                    if self.drag_anim.is_active:
                                        self.drag_anim.begin_settle(target_rect)
                                        self._ensure_drag_anim_timer(bw)
                                    record_last_action(f"drag {action.kind} {a}")
                                    GLib.timeout_add(80, self._refresh_hyprland_snapshot_once)
                                else:
                                    if self.drag_anim.is_active:
                                        self.drag_anim.begin_cancel()
                                        self._ensure_drag_anim_timer(bw)
                                    else:
                                        self._clear_drag_visuals(bw, clear_ghost=True)
                                if self._pending_ws_rebuild:
                                    self._pending_ws_rebuild = False
                                    self._rebuild_workspaces()
                                return True
                            self.drag.cancel()
                            self._drag_meta = None
                            self._clear_drag_visuals(bw, clear_ghost=True)
                            if ev.button in (1, 2, 3):
                                _spawn_detached([sh, a, str(ev.button)])
                            return True

                        def _on_grab_broken(_w, _ev, bw=bot_w):
                            if self.drag.active:
                                self._cancel_active_drag(bw, animate=True)
                            return False

                        card_ev.connect("button-press-event", _on_press)
                        card_ev.connect("motion-notify-event", _on_motion)
                        card_ev.connect("button-release-event", _on_release)
                        card_ev.connect("grab-broken-event", _on_grab_broken)
                        card_ev.connect(
                            "enter-notify-event",
                            lambda _w, _e, c=client, bw=bot_w, cw=card_ev: (
                                self._show_hover_preview(c, bw, cw),
                                False,
                            )[1],
                        )
                        card_ev.connect(
                            "leave-notify-event",
                            lambda _w, _e: (self._schedule_hide_hover_preview(), False)[1],
                        )
                        ws_group.pack_item(card_ev)
                        bot_w._card_widgets[addr] = (ws_id, card_ev)

                    ws_box.pack_start(ws_group, False, False, 0)
                    bot_w._ws_widgets[ws_id] = ws_group

                new_slot = Gtk.Label(label="+")
                new_slot.get_style_context().add_class("demiarch-ws-drop-new")
                new_slot.set_tooltip_text("Drop window here to move to a new workspace")
                new_slot.set_no_show_all(True)
                new_slot.set_visible(False)
                ws_box.pack_start(new_slot, False, False, 0)
                bot_w._new_ws_widget = new_slot

                ws_box.show_all()
                new_slot.set_visible(False)
                bot_w._taskbar_cards = built_cards
                bot_w._taskbar_monitor_width = mon_w
                self._apply_taskbar_card_widths(bot_w)
                if bot_w.get_visible():
                    self._schedule_input_shape(bot_w)
            self._ensure_anim_timer()
            GLib.idle_add(self._sync_taskbar_geometry)

        def _make_sni_icon(self, info, size=18):
            icon_name = info.get("icon_name") or ""
            theme_path = info.get("icon_theme_path") or ""
            if icon_name:
                if os.path.isfile(icon_name):
                    try:
                        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(icon_name, size, size, True)
                        return Gtk.Image.new_from_pixbuf(pb)
                    except GLib.Error:
                        pass
                themes = []
                if theme_path and os.path.isdir(theme_path):
                    custom_theme = Gtk.IconTheme()
                    custom_theme.prepend_search_path(theme_path)
                    themes.append(custom_theme)
                default_theme = Gtk.IconTheme.get_default()
                if default_theme:
                    themes.append(default_theme)
                for theme in themes:
                    if theme.has_icon(icon_name):
                        try:
                            pb = theme.load_icon(icon_name, size, Gtk.IconLookupFlags.FORCE_SIZE)
                            return Gtk.Image.new_from_pixbuf(pb)
                        except GLib.Error:
                            continue
            pixmaps = info.get("icon_pixmap") or []
            if pixmaps:
                best = sorted(pixmaps, key=lambda p: abs(int(p[0]) - size))[0]
                pw, ph, raw = int(best[0]), int(best[1]), bytes(best[2])
                rgba = sni_pixmap_to_rgba(pw, ph, raw)
                if rgba:
                    pb = GdkPixbuf.Pixbuf.new_from_bytes(
                        GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB, True, 8, pw, ph, pw * 4
                    )
                    if pw != size or ph != size:
                        pb = pb.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)
                    return Gtk.Image.new_from_pixbuf(pb)
            return Gtk.Image.new_from_icon_name("application-x-executable", Gtk.IconSize.MENU)

        def _rebuild_tray(self):
            items = [
                info
                for info in self.sni_items.values()
                if str(info.get("status") or "Active") != "Passive"
            ]
            for _top_w, bot_w in self.windows_by_monitor.pairs():
                if not (bot_w and hasattr(bot_w, "_widgets")):
                    continue
                tray_box = bot_w._widgets["tray_box"]
                for child in list(tray_box.get_children()):
                    tray_box.remove(child)
                for info in items:
                    ev = Gtk.EventBox()
                    ev.set_visible_window(False)
                    ev.get_style_context().add_class("demiarch-tray-item")
                    # Tray items are click targets: show the pointer cursor (#533).
                    dg_cursor = _import_demiarch_gtk()
                    if dg_cursor is not None and hasattr(dg_cursor, "set_pointer_cursor"):
                        dg_cursor.set_pointer_cursor(ev)
                    ev.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.SCROLL_MASK)
                    ev.set_tooltip_text(info.get("tooltip") or info.get("title") or "")
                    ev.add(self._make_sni_icon(info, size=18))

                    def _on_tray_click(_w, event, item_info=info):
                        if event.button == 1:
                            if item_info.get("item_is_menu") and item_info.get("menu_path"):
                                return self.sni_host.popup_menu(item_info, event, _w)
                            self.sni_host.activate_item(
                                item_info, "Activate", event.x_root, event.y_root
                            )
                            return True
                        if event.button == 2:
                            self.sni_host.activate_item(
                                item_info, "SecondaryActivate", event.x_root, event.y_root
                            )
                            return True
                        if event.button == 3:
                            return self.sni_host.popup_menu(item_info, event, _w)
                        return False

                    def _on_tray_scroll(_w, event, item_info=info):
                        if event.direction == Gdk.ScrollDirection.UP:
                            self.sni_host.scroll_item(item_info, 1, "vertical")
                        elif event.direction == Gdk.ScrollDirection.DOWN:
                            self.sni_host.scroll_item(item_info, -1, "vertical")
                        elif event.direction == Gdk.ScrollDirection.LEFT:
                            self.sni_host.scroll_item(item_info, -1, "horizontal")
                        elif event.direction == Gdk.ScrollDirection.RIGHT:
                            self.sni_host.scroll_item(item_info, 1, "horizontal")
                        return True

                    ev.connect("button-press-event", _on_tray_click)
                    ev.connect("scroll-event", _on_tray_scroll)
                    ev.show_all()
                    tray_box.pack_start(ev, False, False, 0)
                tray_box.set_visible(bool(items))
                self._update_bottom_right_card_positions(bot_w)
                if bot_w.get_visible():
                    self._schedule_input_shape(bot_w)
            return GLib.SOURCE_REMOVE

        def _apply_swaync_state(self, state):
            self.swaync_state = state
            for _top_w, bot_w in self.windows_by_monitor.pairs():
                if not (bot_w and hasattr(bot_w, "_widgets")):
                    continue
                btn = bot_w._widgets["notifications"]
                btn.set_label(state["label"])
                btn.set_tooltip_text(state["tooltip"])
                ctx = btn.get_style_context()
                if state["dnd"]:
                    ctx.add_class("demiarch-notif-dnd")
                else:
                    ctx.remove_class("demiarch-notif-dnd")
                if state["count"] > 0 and not state["dnd"]:
                    ctx.add_class("demiarch-notif-unread")
                else:
                    ctx.remove_class("demiarch-notif-unread")
                if bot_w.get_visible():
                    self._schedule_input_shape(bot_w)
            return GLib.SOURCE_REMOVE

        def _start_swaync_thread(self):
            def worker():
                backoff = 1.0
                while not _SWAYNC_STOP.is_set():
                    # Starting swaync-client can activate swaync over D-Bus, which must not
                    # happen during logout or shutdown. A crash in a live session still retries.
                    if not _hyprland_session_alive():
                        break
                    proc = None
                    try:
                        proc = spawn_swaync_watcher()
                        if _SWAYNC_STOP.is_set():
                            break
                        backoff = 1.0
                        if proc.stdout is not None:
                            for line in proc.stdout:
                                if _SWAYNC_STOP.is_set():
                                    break
                                st = parse_swaync_line(line)
                                GLib.idle_add(self._apply_swaync_state, st)
                    except OSError:
                        pass
                    finally:
                        stop_child_process(proc)
                        _forget_swaync_watcher(proc)
                    if _SWAYNC_STOP.is_set() or not _hyprland_session_alive():
                        break
                    _SWAYNC_STOP.wait(backoff)
                    backoff = min(10.0, backoff * 2.0)

            threading.Thread(target=worker, daemon=True).start()

        def _fetch_hyprland_snapshot_bg(self):
            # Read before the first hyprctl call: monitors is read first (#564).
            view_seq = self.hypr.view_seq
            monitors = hyprctl_json(["monitors"])
            clients = hyprctl_json(["clients"])
            active = hyprctl_json(["activewindow"])
            return (
                monitors if isinstance(monitors, list) else None,
                clients if isinstance(clients, list) else None,
                active if isinstance(active, dict) else None,
                view_seq,
            )

        def _apply_hyprland_snapshot(self, snapshot):
            monitors, clients, active, view_seq = snapshot
            if snapshot_view_is_stale(snapshot, self.hypr):
                # A workspace or monitor event arrived while this snapshot was being fetched,
                # so its monitors can show the workspace from before that event. Keep the
                # event-updated workspace view, apply the clients and active window, and
                # re-fetch once for fresh monitors (#564).
                self.hypr.apply_snapshot(clients=clients, active_window=active)
                if not self._hypr_snapshot_retried:
                    self._hypr_snapshot_retried = True
                    self._refresh_hyprland_snapshot()
            else:
                self._hypr_snapshot_retried = False
                self.hypr.apply_snapshot(
                    monitors=monitors,
                    clients=clients,
                    active_window=active,
                )
            self._refresh_top_left()
            self._rebuild_workspaces()
            return GLib.SOURCE_REMOVE

        def _refresh_hyprland_snapshot(self):
            self._hypr_worker.trigger()

        def _refresh_hyprland_snapshot_once(self):
            self._refresh_hyprland_snapshot()
            return GLib.SOURCE_REMOVE

        def _handle_hyprland_event(self, line):
            # Runs strictly on the GTK main thread via GLib.idle_add.
            dirty = self.hypr.apply_event(line)
            if not dirty:
                return GLib.SOURCE_REMOVE
            if "config" in dirty:
                self.cfg = apply_reduced_effects(load_config(resolve_hyprland=True))
                self._apply_css()
                self._refresh_pill_margins()
                # Workspace-pill padding follows border_size, so card widths must be re-planned.
                self._replan_taskbar_card_widths()
                self._queue_redraw_all()
            if "monitors" in dirty or "clients" in dirty:
                self._refresh_hyprland_snapshot()
            else:
                if "title" in dirty:
                    self._refresh_top_left()
                if "workspaces" in dirty:
                    self._rebuild_workspaces()
            return GLib.SOURCE_REMOVE

        def _fetch_status_modules_bg(self):
            return {
                "mode": read_mode_status(),
                "updates": read_updates_status(),
                "audio": read_audio_status(),
                "network": read_network_status(),
                "bluetooth": read_bluetooth_status(),
            }

        def _apply_status_modules(self, data):
            mode = data.get("mode") or {}
            upd = data.get("updates") or {}
            audio = data.get("audio") or {}
            net = data.get("network") or {}
            bt = data.get("bluetooth") or {}
            for _top_w, bot_w in self.windows_by_monitor.pairs():
                if not (bot_w and hasattr(bot_w, "_widgets")):
                    continue
                w = bot_w._widgets
                w["mode"].set_label(mode.get("text") or "Float")
                if mode.get("tooltip"):
                    w["mode"].set_tooltip_text(mode["tooltip"])

                upd_text = upd.get("text") or ""
                w["updates"].set_label(upd_text)
                w["updates"].set_visible(bool(upd_text))
                if upd.get("tooltip"):
                    w["updates"].set_tooltip_text(upd["tooltip"])
                upd_ctx = w["updates"].get_style_context()
                if upd.get("class") == "pending":
                    upd_ctx.add_class("demiarch-status-pending")
                    upd_ctx.remove_class("demiarch-status-muted")
                else:
                    upd_ctx.remove_class("demiarch-status-pending")
                    upd_ctx.add_class("demiarch-status-muted")

                w["audio"].set_label(audio.get("text") or "󰕾 --")
                a_ctx = w["audio"].get_style_context()
                if audio.get("muted"):
                    a_ctx.add_class("demiarch-status-muted")
                else:
                    a_ctx.remove_class("demiarch-status-muted")

                w["network"].set_label(net.get("text") or "󰖪 Offline")
                n_ctx = w["network"].get_style_context()
                if net.get("state") == "disconnected":
                    n_ctx.add_class("demiarch-status-muted")
                else:
                    n_ctx.remove_class("demiarch-status-muted")

                w["bluetooth"].set_label(bt.get("text") or "󰂲 Off")
                b_ctx = w["bluetooth"].get_style_context()
                if not bt.get("powered"):
                    b_ctx.add_class("demiarch-status-muted")
                else:
                    b_ctx.remove_class("demiarch-status-muted")

                self._update_bottom_right_card_positions(bot_w)
                if bot_w.get_visible():
                    self._schedule_input_shape(bot_w)
            return GLib.SOURCE_REMOVE

        def _refresh_status_modules(self):
            self._status_worker.trigger()
            return GLib.SOURCE_CONTINUE

        def _needs_anim_tick(self):
            if self.hidden:
                return False
            if self.cfg.get("animate_border_angle", True):
                return True
            return any(tr.has_active() for tr in self.transitions_by_ws.values())

        def _ensure_anim_timer(self):
            if self._needs_anim_tick():
                if self._anim_timer_id == 0:
                    self._anim_timer_id = GLib.timeout_add(33, self._tick_border_angle)
            else:
                self._stop_anim_timer()

        def _stop_anim_timer(self):
            if self._anim_timer_id:
                GLib.source_remove(self._anim_timer_id)
                self._anim_timer_id = 0

        def _tick_border_angle(self):
            if self.hidden:
                return GLib.SOURCE_CONTINUE
            any_moving = False
            for tr in self.transitions_by_ws.values():
                if tr.tick(0.033):
                    any_moving = True
            animate_border = bool(self.cfg.get("animate_border_angle", True))
            if animate_border:
                self.border_angle_deg = (self.border_angle_deg + 1.8) % 360.0
            if animate_border or any_moving:
                self._queue_redraw_all()
                return GLib.SOURCE_CONTINUE
            self._anim_timer_id = 0
            return GLib.SOURCE_REMOVE

        def _auto_hide_on(self):
            return bool(self.cfg.get("auto_hide", False))

        def _edge_hold(self, edge):
            """Holds that keep an edge revealed besides the pointer itself."""
            if self._panel_open or self._popup_grab_active():
                return True
            if edge == "bottom":
                if self.drag.active:
                    return True
                preview = self._preview_win
                if preview is not None and preview.get_visible():
                    return True
            return False

        def _popup_grab_active(self):
            try:
                return Gtk.grab_get_current() is not None
            except Exception:
                return False

        def _iter_bar_edges(self):
            for top_w, bot_w in self.windows_by_monitor.pairs():
                if top_w is not None:
                    yield "top", top_w
                if bot_w is not None:
                    yield "bottom", bot_w

        def _apply_exclusive_zones(self):
            zone = compute_bar_exclusive_zone(self.cfg)
            for _edge, win in self._iter_bar_edges():
                try:
                    GtkLayerShell.set_exclusive_zone(win, int(zone))
                except Exception:
                    pass

        def _apply_auto_hide_visual(self, edge, win):
            state = getattr(win, "_autohide", None)
            if state is None:
                return
            bar_h = int(self.cfg.get("bar_height", BAR_HEIGHT))
            progress = state.progress if self._auto_hide_on() else 0.0
            margin = auto_hide_layer_margin(progress, bar_h)
            opacity = auto_hide_opacity(progress)
            edge_enum = GtkLayerShell.Edge.TOP if edge == "top" else GtkLayerShell.Edge.BOTTOM
            try:
                GtkLayerShell.set_margin(win, edge_enum, int(margin))
            except Exception:
                pass
            try:
                win.set_opacity(opacity)
            except Exception:
                pass
            hidden_now = progress >= 0.999
            if getattr(win, "_autohide_input_hidden", None) != hidden_now:
                win._autohide_input_hidden = hidden_now
                self._schedule_input_shape(win)
            self._sync_edge_trigger(edge, win, hidden_now)

        def _sync_edge_trigger(self, edge, win, hidden_now):
            trigger = getattr(win, "_trigger", None)
            want = (
                self._auto_hide_on()
                and hidden_now
                and not self.hidden
                and win.get_visible()
            )
            if want and trigger is None:
                trigger = self._build_edge_trigger(edge, win)
                win._trigger = trigger
            if trigger is None:
                return
            if want:
                trigger.show_all()
            else:
                state = getattr(win, "_autohide", None)
                if (
                    trigger.get_visible()
                    and state is not None
                    and "trigger" in state.pointer_sources
                ):
                    # The strip sits above the revealed bar; keep the hover on the bar.
                    state.set_pointer(True, "bar")
                trigger.hide()
                if state is not None:
                    state.set_pointer(False, "trigger")

        def _build_edge_trigger(self, edge, bar_win):
            trigger = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            trigger.set_decorated(False)
            trigger.set_app_paintable(True)
            visual = trigger.get_screen().get_rgba_visual()
            if visual:
                trigger.set_visual(visual)
            try:
                GtkLayerShell.init_for_window(trigger)
                # Overlay keeps the reveal strip reachable above ordinary windows.
                GtkLayerShell.set_layer(trigger, GtkLayerShell.Layer.OVERLAY)
                GtkLayerShell.set_namespace(trigger, "demiarch-bar-autohide")
                GtkLayerShell.set_keyboard_mode(trigger, GtkLayerShell.KeyboardMode.NONE)
                GtkLayerShell.set_exclusive_zone(trigger, -1)
                monitor = getattr(bar_win, "_monitor", None)
                if monitor is not None:
                    GtkLayerShell.set_monitor(trigger, monitor)
                GtkLayerShell.set_anchor(trigger, GtkLayerShell.Edge.LEFT, True)
                GtkLayerShell.set_anchor(trigger, GtkLayerShell.Edge.RIGHT, True)
                GtkLayerShell.set_anchor(
                    trigger,
                    GtkLayerShell.Edge.TOP if edge == "top" else GtkLayerShell.Edge.BOTTOM,
                    True,
                )
            except Exception:
                pass
            trigger.set_size_request(-1, AUTO_HIDE_TRIGGER_PX)
            trigger.add_events(
                Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
            )

            def _draw(_w, cr):
                cr.set_source_rgba(0, 0, 0, 0)
                cr.set_operator(1)  # cairo.OPERATOR_SOURCE
                cr.paint()
                return False

            trigger.connect("draw", _draw)
            trigger.connect(
                "enter-notify-event",
                lambda _w, ev, e=edge, bw=bar_win: self._on_edge_pointer(e, bw, True, ev, "trigger"),
            )
            trigger.connect(
                "leave-notify-event",
                lambda _w, ev, e=edge, bw=bar_win: self._on_edge_pointer(e, bw, False, ev, "trigger"),
            )
            trigger._edge = edge
            return trigger

        def _on_edge_pointer(self, edge, win, inside, event, source="bar"):
            detail = getattr(event, "detail", None)
            if detail == Gdk.NotifyType.INFERIOR:
                return False
            state = getattr(win, "_autohide", None)
            if state is None or not self._auto_hide_on():
                return False
            state.set_pointer(inside, source)
            if inside:
                state.idle_since = None
            self._ensure_auto_hide_timer()
            return False

        def _on_bottom_bar_preview_leave(self, win, event):
            """Fallback hide for the hover preview that does not depend on the card (#592).

            Rebuilds replace taskbar cards. The bottom bar persists, and its input region
            is limited to the visible pills, so leaving a visible pill into the transparent
            area of the full-width window also sends this leave event.
            """
            if getattr(event, "detail", None) == Gdk.NotifyType.INFERIOR:
                return False
            preview = getattr(self, "_preview_win", None)
            if preview is None or not preview.get_visible():
                return False
            owner = getattr(self, "_preview_bar", None)
            if owner is not None and owner is not win:
                return False
            if not self._preview_hide_id:
                self._schedule_hide_hover_preview()
            return False

        def _wire_bar_pointer(self, win, edge):
            win._edge = edge
            win._autohide = AutoHideEdge()
            win._trigger = None
            win.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
            win.connect(
                "enter-notify-event",
                lambda _w, ev, e=edge, bw=win: self._on_edge_pointer(e, bw, True, ev),
            )
            win.connect(
                "leave-notify-event",
                lambda _w, ev, e=edge, bw=win: self._on_edge_pointer(e, bw, False, ev),
            )
            if edge == "bottom":
                win.connect(
                    "leave-notify-event",
                    lambda _w, ev, bw=win: self._on_bottom_bar_preview_leave(bw, ev),
                )

        def _ensure_auto_hide_timer(self):
            if self._auto_hide_timer_id:
                return
            if not self._auto_hide_on():
                return
            self._auto_hide_timer_id = GLib.timeout_add(33, self._tick_auto_hide)

        def _stop_auto_hide_timer(self):
            if self._auto_hide_timer_id:
                GLib.source_remove(self._auto_hide_timer_id)
                self._auto_hide_timer_id = 0

        def _tick_auto_hide(self):
            if not self._auto_hide_on():
                self._auto_hide_timer_id = 0
                self._reset_auto_hide()
                return GLib.SOURCE_REMOVE
            now = time.monotonic()
            if now - self._panel_checked_at >= (AUTO_HIDE_POLL_MS / 1000.0):
                self._panel_checked_at = now
                self._panel_worker.trigger()
            for edge, win in self._iter_bar_edges():
                state = getattr(win, "_autohide", None)
                if state is None:
                    continue
                state.update(now, hold=self._edge_hold(edge), enabled=True)
                self._apply_auto_hide_visual(edge, win)
            return GLib.SOURCE_CONTINUE

        def _apply_panel_open(self, is_open):
            self._panel_open = bool(is_open)

        def _reset_auto_hide(self):
            for edge, win in self._iter_bar_edges():
                state = getattr(win, "_autohide", None)
                if state is not None:
                    state.reset_revealed()
                    state.pointer_inside = False
                    state.pointer_sources.clear()
                self._apply_auto_hide_visual(edge, win)
            self._apply_exclusive_zones()

        def _sync_auto_hide_mode(self):
            """Apply exclusive zone and start or stop auto-hide after config changes."""
            self._apply_exclusive_zones()
            if self._auto_hide_on() and not self.hidden:
                self._ensure_auto_hide_timer()
            else:
                self._stop_auto_hide_timer()
                self._reset_auto_hide()

        def _start_timers(self):
            GLib.timeout_add(1000, self._refresh_clock)
            GLib.timeout_add(5000, self._refresh_status_modules)
            self._ensure_anim_timer()
            self._sync_auto_hide_mode()
            self._refresh_clock()
            self._refresh_top_left()
            self._refresh_status_modules()

        def _start_hyprland_socket_thread(self):
            sig = discover_hyprland_signature()
            if not sig:
                return
            os.environ.setdefault("HYPRLAND_INSTANCE_SIGNATURE", sig)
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
                                    # Never mutate self.hypr off the GTK thread.
                                    GLib.idle_add(self._handle_hyprland_event, line)
                    except OSError:
                        time.sleep(backoff)
                        backoff = min(5.0, backoff * 2.0)

            threading.Thread(target=worker, daemon=True).start()

    try:
        DemiArchBarApp()
        record_last_action("start")
        Gtk.main()
    except Exception:
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        raise
    finally:
        stop_swaync_watchers()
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
    print(f"running: {'yes' if st['running'] else 'no'}" + (f" (pid {st['pid']})" if st["pid"] else ""))
    print(f"visible: {'yes' if st['visible'] else 'no'}")
    print(f"height: {st['bar_height']}px")
    print(f"workspaces: {st['workspace_count']}")
    print(f"auto_hide: {'on' if st['auto_hide'] else 'off'}")
    print(f"spatial_taskbar_order: {'on' if st['spatial_taskbar_order'] else 'off'}")
    print(f"chrome_dnd: {'on' if st['chrome_dnd'] else 'off'}")
    print(f"follow_dragged_window: {st['follow_dragged_window']}")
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
    # Report the border size and corner rounding the bar actually draws, which follow Hyprland
    # unless bar.json overrides them. Reading does not save, so these values are not persisted.
    cfg = load_config(resolve_hyprland=True)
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
    if str(args.key) == "bar_height":
        # The bars cannot draw below their content floor, so raise smaller values to it.
        floor = bar_height_floor(load_config(resolve_hyprland=True))
        if int(new_val) < floor:
            print(
                f"bar_height {new_val} is below the {floor}px minimum the bars can draw; using {floor}",
                file=sys.stderr,
            )
            updated["bar_height"] = new_val = floor
    if args.dry_run:
        payload = {"dry_run": True, "key": args.key, "value": new_val, "config_path": bar_config_path()}
        if args.json:
            print(json.dumps(payload, sort_keys=True))
        else:
            print(f"dry-run: set {args.key} = {new_val}")
        return 0
    save_config(updated, explicit_keys=(str(args.key),))
    # Popup dimming is read when the next popup opens; the bar itself does not need a reload.
    if str(args.key) in ("popup_dim", "popup_dim_opacity"):
        reloaded = False
        clearance = os.path.join(os.path.dirname(os.path.realpath(__file__)), "notification-clearance.py")
        if os.path.isfile(clearance):
            try:
                subprocess.run(
                    [sys.executable, clearance, "apply"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
    else:
        reloaded = signal_running_bar(signal.SIGUSR2)
    record_last_action(f"set {args.key}={new_val}")
    payload = {"dry_run": False, "key": args.key, "value": new_val, "reloaded": reloaded}
    if args.json:
        print(json.dumps(payload, sort_keys=True))
    else:
        print(f"set {args.key} = {new_val}" + (" (reloaded)" if reloaded else ""))
    return 0


def cmd_auto_hide(args):
    cfg = load_config()
    action = (args.action or "status").lower()
    if action == "status":
        enabled = bool(cfg["auto_hide"])
        if args.json:
            print(json.dumps({"auto_hide": enabled}, sort_keys=True))
        else:
            print(f"auto-hide: {'on' if enabled else 'off'}")
        return 0
    if action not in ("on", "off"):
        print(f"unknown auto-hide action: {action}", file=sys.stderr)
        return 2

    updated = copy.deepcopy(cfg)
    updated["auto_hide"] = action == "on"
    updated = validate_config(updated)
    enabled = bool(updated["auto_hide"])

    if args.dry_run:
        payload = {"dry_run": True, "auto_hide": enabled}
        if args.json:
            print(json.dumps(payload, sort_keys=True))
        else:
            print(f"dry-run: auto-hide {'on' if enabled else 'off'}")
        return 0

    save_config(updated)
    reloaded = signal_running_bar(signal.SIGUSR2)
    record_last_action(f"auto-hide {'on' if enabled else 'off'}")
    payload = {"dry_run": False, "auto_hide": enabled, "reloaded": reloaded}
    if args.json:
        print(json.dumps(payload, sort_keys=True))
    else:
        print(f"auto-hide: {'on' if enabled else 'off'}" + (" [reloaded]" if reloaded else ""))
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
    g.add_argument("key", nargs="?", help="Optional top-level or dotted key (e.g. auto_hide)")
    g.add_argument("--json", action="store_true", help="Output JSON")

    s = sub.add_parser("set", help="Set a config key without hand-editing bar.json")
    s.add_argument("key", help="Top-level or dotted key (e.g. auto_hide, bar_height)")
    s.add_argument("value", help="New value")
    s.add_argument("--dry-run", action="store_true", help="Preview change without saving")
    s.add_argument("--json", action="store_true", help="Output JSON")

    ah = sub.add_parser("auto-hide", help="Inspect or toggle Windows-style bar auto-hide")
    ah.add_argument("action", nargs="?", default="status", choices=["status", "on", "off"])
    ah.add_argument("--dry-run", action="store_true", help="Preview change without saving")
    ah.add_argument("--json", action="store_true", help="Output JSON")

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
        install_early_signal_guards()
        run_bar_daemon()
        return 0
    handlers = {
        "status": cmd_status,
        "last": cmd_last,
        "get": cmd_get,
        "set": cmd_set,
        "auto-hide": cmd_auto_hide,
        "reload": cmd_reload,
        "geometry": cmd_geometry,
        "reset": cmd_reset,
    }
    return handlers[cmd](args)


if __name__ == "__main__":
    if "run" in sys.argv[1:]:
        install_early_signal_guards()
    raise SystemExit(main())


