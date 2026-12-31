#!/usr/bin/env python3
"""Displays: native GTK3 multi-monitor settings app and CLI for Hyprland (demiArch #289).

Replaces the rofi-based display menu with a visual 2D monitor arrangement canvas (drag-and-drop
with edge snapping, alignment guides, and on-screen Identify overlays), full per-monitor
configuration (enable/disable, resolution, refresh rate, scaling, rotation/transform, extended
vs mirrored, VRR, bit depth / HDR, primary monitor), safe apply with a revert countdown timer in its own confirmation popup,
clean ~/.config/hypr/display.lua persistence applied live via `hyprctl eval`, and saved
per-hardware-set hotplug profiles.

CLI usage (also reachable through display.sh):
  displays.py                        open the Displays GTK window
  displays.py status [--json]        current monitors, matched profile, config path, last action
  displays.py last                   print the last recorded action
  displays.py list                   connected monitors (NAME<TAB>MODE<TAB>SCALE<TAB>DESC)
  displays.py resolutions NAME       supported resolutions for NAME, largest first
  displays.py rates NAME WxH         supported refresh rates for NAME at WxH, fastest first
  displays.py set NAME [OPTIONS]     change one monitor's settings (--dry-run, --no-confirm)
  displays.py enable NAME            enable a disabled output (--dry-run)
  displays.py disable NAME           disable an output (--dry-run)
  displays.py primary NAME           mark NAME as the primary monitor (--dry-run)
  displays.py mirror NAME SOURCE     mirror NAME onto SOURCE (--dry-run)
  displays.py extend NAME            stop mirroring NAME (--dry-run)
  displays.py arrange NAME=XxY ...   set positions for one or more monitors (--dry-run)
  displays.py apply NAME MODE SCALE  apply mode and scale with revert countdown (or --no-confirm)
  displays.py reset [NAME]           remove saved overrides for NAME or all monitors
  displays.py profiles [SUBCOMMAND]  list, match, save, apply, or delete hardware-set profiles
  displays.py identify [--seconds N] show on-screen monitor badges (--dry-run prints plan)
  displays.py hotplug [apply|watch]  apply matching saved profile once or watch Hyprland events
"""
import argparse
import copy
import ctypes
import datetime
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import math
import os
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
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

IDENTIFY_NAMESPACE = "demiarch-display-identify"
DEFAULT_CONFIRM_SECONDS = 15
DEFAULT_SNAP_THRESHOLD = 28

SCALE_STEPS = (1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 3.0)

TRANSFORMS = (
    (0, "Normal (0°)"),
    (1, "90°"),
    (2, "180°"),
    (3, "270°"),
    (4, "Flipped"),
    (5, "Flipped 90°"),
    (6, "Flipped 180°"),
    (7, "Flipped 270°"),
)

VRR_MODES = (
    (0, "Off"),
    (1, "On"),
    (2, "Fullscreen only"),
)

CM_PRESETS = (
    ("auto", "Auto"),
    ("srgb", "sRGB"),
    ("wide", "Wide"),
    ("edid", "EDID"),
    ("hdr", "HDR"),
    ("hdredid", "HDR (EDID)"),
)

VALID_CM = {k for k, _ in CM_PRESETS}
HDR_CM = ("hdr", "hdredid")
SDR_DEFAULTS = {
    "sdr_eotf": "gamma22",
    "sdrbrightness": 1.2,
    "sdrsaturation": 1.0,
    "sdr_min_luminance": 0.2,
    "sdr_max_luminance": 80,
}
SDR_LIVE_KEYS = {
    "sdrbrightness": "sdrBrightness",
    "sdrsaturation": "sdrSaturation",
    "sdr_min_luminance": "sdrMinLuminance",
    "sdr_max_luminance": "sdrMaxLuminance",
}
SDR_EOTF_ALIASES = {
    "default": "default", "0": "default",
    "auto": "auto",
    "srgb": "srgb", "3": "srgb",
    "gamma22": "gamma22", "1": "gamma22",
    "gamma22force": "gamma22force", "2": "gamma22force",
}
VALID_BITDEPTHS = (8, 10)
VALID_VRR_TEXT = {"0": 0, "off": 0, "false": 0, "1": 1, "on": 1, "true": 1, "2": 2, "fullscreen": 2}


# ─────────────────────────────────────────────────────────────────────────── paths & IO ──

def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def state_home():
    return os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")


def runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or "/tmp"


def display_lua_path():
    return os.path.join(config_home(), "hypr", "display.lua")


def profiles_path():
    return os.path.join(config_home(), "demiarch", "display-profiles.json")


def last_action_path():
    return os.path.join(state_home(), "demiarch", "displays-last")


def confirm_seconds():
    raw = os.environ.get("DEMIARCH_DISPLAY_CONFIRM_SECONDS", str(DEFAULT_CONFIRM_SECONDS))
    try:
        val = int(raw)
        return val if val >= 0 else DEFAULT_CONFIRM_SECONDS
    except ValueError:
        return DEFAULT_CONFIRM_SECONDS


def atomic_write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".displays-tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record_last_action(message):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{stamp} {message}\n"
    try:
        atomic_write(last_action_path(), line)
    except OSError:
        pass
    return line.strip()


def read_last_action():
    try:
        with open(last_action_path(), encoding="utf-8") as fh:
            text = fh.read().strip()
            return text or "none"
    except OSError:
        return "none"


def sync_xdpi():
    xdpi = os.path.join(HERE, "xdpi.sh")
    if os.path.isfile(xdpi) and os.access(xdpi, os.X_OK):
        try:
            subprocess.run([xdpi], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


def notify(title, body):
    try:
        subprocess.run(
            ["notify-send", "-a", "Displays", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        pass


# ──────────────────────────────────────────────────────────────────── formatting helpers ──

def fmt_rate(rate):
    return f"{float(rate):.2f}"


def fmt_scale(scale):
    if isinstance(scale, str) and scale.strip().lower() == "auto":
        return "auto"
    val = float(scale)
    if val <= 0:
        raise ValueError(f"invalid scale: {scale}")
    text = f"{val:g}"
    return text


def lua_quote(value):
    s = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{s}"'


def parse_mode_string(mode):
    """Parse 'WIDTHxHEIGHT@RATE' (or with trailing Hz). Returns (w, h, rate) or None."""
    if not mode or not isinstance(mode, str):
        return None
    m = re.match(r"^(\d+)x(\d+)@(\d+(?:\.\d+)?)(?:Hz)?$", mode.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), float(m.group(3))


def parse_position_string(pos):
    if isinstance(pos, (tuple, list)) and len(pos) == 2:
        return int(pos[0]), int(pos[1])
    if not isinstance(pos, str):
        return None
    m = re.match(r"^(-?\d+)x(-?\d+)$", pos.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def normalize_vrr(value):
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        if value in (0, 1, 2):
            return value
        raise ValueError(f"invalid vrr value: {value}")
    key = str(value).strip().lower()
    if key in VALID_VRR_TEXT:
        return VALID_VRR_TEXT[key]
    raise ValueError(f"invalid vrr value: {value} (expected 0/off, 1/on, 2/fullscreen)")


def normalize_transform(value):
    try:
        t = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"invalid transform: {value} (expected 0..7)")
    if not 0 <= t <= 7:
        raise ValueError(f"invalid transform: {value} (expected 0..7)")
    return t


def normalize_bitdepth(value):
    try:
        b = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"invalid bitdepth: {value} (expected 8 or 10)")
    if b not in VALID_BITDEPTHS:
        raise ValueError(f"invalid bitdepth: {value} (expected 8 or 10)")
    return b


def normalize_cm(value):
    cm = str(value).strip().lower()
    if cm not in VALID_CM:
        raise ValueError(f"invalid color management preset: {value} (expected {', '.join(sorted(VALID_CM))})")
    return cm


# ──────────────────────────────────────────────────────────────────── Hyprland IPC / data ──

def is_hdr(cfg):
    return str((cfg or {}).get("cm") or "auto").lower() in HDR_CM


def normalize_sdr(key, value, strict=False):
    """Validate one SDR-in-HDR monitor option."""
    if key == "sdr_eotf":
        eotf = SDR_EOTF_ALIASES.get(str(value).strip().lower())
        if eotf is None:
            raise ValueError(
                f"invalid sdr_eotf: {value} (expected default, auto, srgb, gamma22 or gamma22force)"
            )
        return eotf
    try:
        if isinstance(value, bool):
            raise ValueError()
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"invalid {key}: {value} (expected a number)") from None
    if not math.isfinite(num):
        raise ValueError(f"invalid {key}: {value} (expected a finite number)")
    limits = {
        "sdrbrightness": (0.5, 3.0),
        "sdrsaturation": (0.0, 2.0),
        "sdr_min_luminance": (0.0, math.inf),
        "sdr_max_luminance": (0.0, math.inf),
    }
    low, high = limits[key]
    if not strict:
        low, high = 0.0, math.inf
    if not low <= num <= high:
        if high == math.inf:
            raise ValueError(f"invalid {key}: {value} (expected {low:g} or more)")
        raise ValueError(f"invalid {key}: {value} (expected {low:g} to {high:g})")
    if key == "sdr_max_luminance":
        if not num.is_integer():
            raise ValueError(f"invalid {key}: {value} (expected a whole number)")
        return int(num)
    return num


def sdr_fields(cfg, live=False):
    """Return the valid SDR options stored in, or reported live for, an HDR monitor."""
    if not is_hdr(cfg):
        return {}
    out = {}
    for key in SDR_DEFAULTS:
        source = SDR_LIVE_KEYS.get(key, key) if live else key
        if source in cfg and cfg[source] is not None:
            try:
                value = normalize_sdr(key, cfg[source])
            except ValueError:
                continue
            if live and isinstance(value, float):
                value = round(value, 6)
            out[key] = value
    return out


def cli_sdr(key):
    def parse(value):
        try:
            return normalize_sdr(key, value, strict=True)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from None
    return parse


def run_hyprctl(args, timeout=10):
    return subprocess.run(
        ["hyprctl", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def load_monitors_raw():
    """Return list of raw Hyprland monitor dicts (including disabled outputs when available)."""
    for cmd in (["monitors", "all", "-j"], ["monitors", "-j"]):
        try:
            res = run_hyprctl(cmd)
        except (OSError, subprocess.SubprocessError):
            return []
        if res.returncode == 0 and res.stdout.strip():
            try:
                data = json.loads(res.stdout)
                if isinstance(data, list):
                    return data
            except json.JSONDecodeError:
                continue
    return []


def parse_available_modes(raw_modes):
    """Return list of (width, height, rate) from Hyprland availableModes, skipping interlaced."""
    modes = []
    seen = set()
    for entry in raw_modes or []:
        if not isinstance(entry, str):
            continue
        if "i@" in entry or entry.endswith("i"):
            continue
        parsed = parse_mode_string(entry)
        if not parsed:
            continue
        key = (parsed[0], parsed[1], round(parsed[2], 2))
        if key not in seen:
            seen.add(key)
            modes.append((parsed[0], parsed[1], round(parsed[2], 2)))
    return modes


def available_resolutions(mon):
    """Unique 'WxH' resolutions for a monitor, largest area first."""
    modes = parse_available_modes(mon.get("availableModes"))
    if not modes and mon.get("width") and mon.get("height"):
        modes = [(int(mon["width"]), int(mon["height"]), float(mon.get("refreshRate") or 60.0))]
    unique = {}
    for w, h, _ in modes:
        unique[(w, h)] = w * h
    ordered = sorted(unique.keys(), key=lambda wh: (wh[0] * wh[1], wh[0], wh[1]), reverse=True)
    return [f"{w}x{h}" for w, h in ordered]


def available_rates(mon, resolution):
    """Unique formatted refresh rates for a monitor at WxH, fastest first."""
    m = re.match(r"^(\d+)x(\d+)$", str(resolution).strip())
    if not m:
        return []
    tw, th = int(m.group(1)), int(m.group(2))
    rates = {
        round(r, 2)
        for w, h, r in parse_available_modes(mon.get("availableModes"))
        if w == tw and h == th
    }
    if not rates and int(mon.get("width") or 0) == tw and int(mon.get("height") or 0) == th:
        r = float(mon.get("refreshRate") or 60.0)
        if r > 0:
            rates.add(round(r, 2))
    return [fmt_rate(r) for r in sorted(rates, reverse=True)]


def detect_bitdepth(raw):
    if "bitdepth" in raw and raw["bitdepth"] in (8, 10):
        return int(raw["bitdepth"])
    fmt = str(raw.get("currentFormat") or "").upper()
    if "2101010" in fmt or "16161616" in fmt or "10BIT" in fmt:
        return 10
    return 8


def detect_hdr_support(raw):
    if raw.get("supportsHdr") is True or raw.get("hdr") is True:
        return True
    cm = str(raw.get("colorManagementPreset") or raw.get("cm") or "").lower()
    if "hdr" in cm:
        return True
    if detect_bitdepth(raw) >= 10 and raw.get("supportsWideColor") is True:
        return True
    return False


def resolve_mirror_target(mirror_of, raw_monitors):
    """Map Hyprland's mirrorOf (numeric monitor id, or "none") to the mirrored monitor's name.

    Accepts int or numeric-string ids and passes through a value that is already a known
    monitor name. Returns None for "none", empty, or unresolved values.
    """
    if mirror_of is None or isinstance(mirror_of, bool):
        return None
    text = str(mirror_of).strip()
    if not text or text.lower() == "none":
        return None
    names = [str(m.get("name")) for m in raw_monitors or [] if m.get("name")]
    if text in names:
        return text
    if re.fullmatch(r"-?\d+", text):
        wanted = int(text)
        for m in raw_monitors or []:
            if m.get("id") is None or not m.get("name"):
                continue
            try:
                if int(m["id"]) == wanted:
                    return str(m["name"])
            except (TypeError, ValueError):
                continue
        return None
    # Non-numeric value that is not currently connected: keep it as a name.
    return text


def monitor_to_config(raw, raw_monitors=None):
    """Convert a raw Hyprland monitor dict into a normalized monitor config dict."""
    w = int(raw.get("width") or 0)
    h = int(raw.get("height") or 0)
    r = float(raw.get("refreshRate") or 60.0)
    disabled = bool(raw.get("disabled", False))
    mode = f"{w}x{h}@{fmt_rate(r)}" if (w > 0 and h > 0) else "preferred"
    scale_raw = raw.get("scale", 1)
    scale = float(scale_raw) if scale_raw not in (None, "", "auto") else 1.0
    mirror = resolve_mirror_target(raw.get("mirrorOf"), raw_monitors if raw_monitors is not None else [raw])
    vrr_raw = raw.get("vrr", 0)
    vrr = 1 if vrr_raw is True else (0 if vrr_raw is False else int(vrr_raw or 0))
    cm = str(raw.get("colorManagementPreset") or raw.get("cm") or "auto").lower()
    if cm not in VALID_CM:
        cm = "auto"
    return {
        "name": str(raw.get("name") or ""),
        "description": str(raw.get("description") or ""),
        "make": str(raw.get("make") or ""),
        "model": str(raw.get("model") or ""),
        "serial": str(raw.get("serial") or ""),
        "disabled": disabled,
        "mode": mode,
        "width": w,
        "height": h,
        "refreshRate": round(r, 2),
        "x": int(raw.get("x") or 0),
        "y": int(raw.get("y") or 0),
        "scale": scale,
        "transform": int(raw.get("transform") or 0),
        "mirror": mirror,
        "vrr": vrr,
        "bitdepth": detect_bitdepth(raw),
        "cm": cm,
        **sdr_fields({**raw, "cm": cm}, live=True),
        "supports_hdr": detect_hdr_support(raw),
        "focused": bool(raw.get("focused", False)),
        "availableModes": list(raw.get("availableModes") or []),
    }


def configured_vrr_for(name, saved_monitors, profile_monitors):
    """Return the explicitly configured vrr (0/1/2) for a monitor, or None.

    display.lua wins over the matched hardware-set profile.
    """
    for source in (saved_monitors or {}, profile_monitors or {}):
        entry = source.get(name)
        if isinstance(entry, dict) and "vrr" in entry and not entry.get("disabled"):
            try:
                return normalize_vrr(entry["vrr"])
            except ValueError:
                continue
    return None


def load_monitors():
    raw = [m for m in load_monitors_raw() if m.get("name")]
    configs = [monitor_to_config(m, raw) for m in raw]
    # Hyprland reports vrr as the currently active adaptive-sync boolean, not the configured
    # 0/1/2, so keep an explicit configured value from display.lua or the matched profile.
    saved = read_display_lua().get("monitors") or {}
    matched = match_profile(configs) if configs else None
    prof = (matched or {}).get("monitors") or {}
    for cfg in configs:
        explicit = configured_vrr_for(cfg["name"], saved, prof)
        if explicit is not None:
            cfg["vrr"] = explicit
        if is_hdr(cfg):
            configured = {}
            # display.lua wins over the matched profile. hyprctl does not report sdr_eotf.
            for source in (prof, saved):
                entry = source.get(cfg["name"])
                if isinstance(entry, dict) and not entry.get("disabled"):
                    configured.update(sdr_fields(entry))
            previous = dict(sdr_fields(cfg))
            previous["sdr_eotf"] = configured.get("sdr_eotf", "default")
            for key, value in configured.items():
                if key == "sdr_eotf" or key not in cfg:
                    cfg[key] = value
            if not configured and not cfg.get("disabled"):
                # HDR saved before these options existed uses Hyprland's brightness of 1.0.
                # Offer the new defaults on the next apply, keeping any custom live values.
                if cfg.get("sdrbrightness") == 1.0:
                    cfg.pop("sdrbrightness")
                cfg["_sdr_previous"] = previous
    return configs


# ────────────────────────────────────────────────────────── display.lua serialization ──

def format_monitor_lua(cfg):
    """Render one hl.monitor({ ... }) Lua call."""
    name = cfg["name"]
    if cfg.get("disabled"):
        return f"hl.monitor({{ output = {lua_quote(name)}, disabled = true }})"

    mode = cfg.get("mode") or "preferred"
    if cfg.get("position") is not None:
        pos = str(cfg["position"])
    else:
        pos = f"{int(cfg.get('x', 0))}x{int(cfg.get('y', 0))}"

    scale = cfg.get("scale", 1)
    scale_str = lua_quote("auto") if str(scale).lower() == "auto" else fmt_scale(scale)
    transform = int(cfg.get("transform", 0))

    parts = [
        f"output = {lua_quote(name)}",
        f"mode = {lua_quote(mode)}",
        f"position = {lua_quote(pos)}",
        f"scale = {scale_str}",
        f"transform = {transform}",
    ]
    mirror = cfg.get("mirror")
    if mirror and mirror != "none":
        parts.append(f"mirror = {lua_quote(mirror)}")
    vrr = int(cfg.get("vrr") or 0)
    if vrr in (1, 2):
        parts.append(f"vrr = {vrr}")
    bitdepth = int(cfg.get("bitdepth") or 8)
    if bitdepth == 10:
        parts.append("bitdepth = 10")
    cm = str(cfg.get("cm") or "auto").lower()
    if cm in VALID_CM and cm != "auto":
        parts.append(f"cm = {lua_quote(cm)}")
    if cm in HDR_CM:
        values = sdr_fields(cfg)
        for key, default in SDR_DEFAULTS.items():
            value = values.get(key, default)
            if key == "sdr_eotf":
                text = lua_quote(value)
            elif key == "sdr_max_luminance":
                text = str(int(value))
            else:
                text = format(float(value), ".10f").rstrip("0").rstrip(".")
            parts.append(f"{key} = {text}")

    return "hl.monitor({ " + ", ".join(parts) + " })"


def parse_display_lua(text):
    """Parse ~/.config/hypr/display.lua into {'primary': str|None, 'monitors': {name: dict}}."""
    primary = None
    monitors = {}
    for line in (text or "").splitlines():
        pm = re.match(r"^--\s*primary:\s*(\S+)\s*$", line.strip())
        if pm:
            primary = pm.group(1)
            continue
        hm = re.match(r"^hl\.monitor\(\{(.*)\}\)\s*$", line.strip())
        if not hm:
            continue
        body = hm.group(1)
        fields = {}
        for km in re.finditer(r'(\w+)\s*=\s*("([^"\\]*(?:\\.[^"\\]*)*)"|true|false|-?\d+(?:\.\d+)?)', body):
            key = km.group(1)
            raw_val = km.group(2)
            if raw_val.startswith('"'):
                val = raw_val[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            elif raw_val == "true":
                val = True
            elif raw_val == "false":
                val = False
            elif "." in raw_val:
                val = float(raw_val)
            else:
                val = int(raw_val)
            fields[key] = val
        out = fields.get("output")
        if not out:
            continue
        pos = parse_position_string(str(fields.get("position", "")))
        entry = {
            "name": out,
            "disabled": bool(fields.get("disabled", False)),
            "mode": str(fields.get("mode", "preferred")),
            "x": pos[0] if pos else 0,
            "y": pos[1] if pos else 0,
            "position": str(fields["position"]) if "position" in fields and pos is None else None,
            "scale": fields.get("scale", 1),
            "transform": int(fields.get("transform", 0)),
            "mirror": fields.get("mirror") or None,
            "bitdepth": int(fields.get("bitdepth", 8)),
            "cm": str(fields.get("cm", "auto")),
        }
        # Only record vrr when the line sets it, so older entries without vrr
        # fall through to the matched profile or the live adaptive-sync state.
        if "vrr" in fields:
            entry["vrr"] = int(fields["vrr"])
        entry.update(sdr_fields({**fields, "cm": entry["cm"]}))
        monitors[out] = entry
    return {"primary": primary, "monitors": monitors}


def read_display_lua():
    path = display_lua_path()
    if not os.path.isfile(path):
        return {"primary": None, "monitors": {}}
    try:
        with open(path, encoding="utf-8") as fh:
            return parse_display_lua(fh.read())
    except OSError:
        return {"primary": None, "monitors": {}}


def render_display_lua(configs, primary=None):
    """Render complete ~/.config/hypr/display.lua text from a list/dict of monitor configs."""
    items = list(configs.values()) if isinstance(configs, dict) else list(configs)
    if primary:
        items.sort(key=lambda c: (0 if c["name"] == primary else 1, c["name"]))
    else:
        items.sort(key=lambda c: c["name"])

    lines = [
        "-- Saved by Displays (display.sh / displays.py). Loaded by hyprland.lua right after",
        "-- hardware.lua, so these win over the auto-detected settings. Delete this file, or use",
        "-- Reset in Displays, to go back to hardware.lua.",
    ]
    if primary:
        lines.append(f"-- primary: {primary}")
    lines.append("")
    for cfg in items:
        lines.append(format_monitor_lua(cfg))
    lines.append("")
    return "\n".join(lines)


def write_display_lua(configs, primary=None):
    path = display_lua_path()
    if not configs:
        if os.path.exists(path):
            os.unlink(path)
        return path
    atomic_write(path, render_display_lua(configs, primary=primary))
    return path


# ────────────────────────────────────────────────────── 2D arrangement & snapping math ──

def logical_size(cfg):
    """Effective logical (width, height) in Hyprland layout coordinates."""
    w = int(cfg.get("width") or 0)
    h = int(cfg.get("height") or 0)
    parsed = parse_mode_string(cfg.get("mode") or "")
    if parsed:
        w, h = parsed[0], parsed[1]
    if w <= 0 or h <= 0:
        w, h = 1920, 1080
    scale_raw = cfg.get("scale", 1.0)
    scale = 1.0 if str(scale_raw).lower() == "auto" else max(0.25, float(scale_raw))
    lw = max(1, int(round(w / scale)))
    lh = max(1, int(round(h / scale)))
    if int(cfg.get("transform", 0)) in (1, 3, 5, 7):
        lw, lh = lh, lw
    return lw, lh


def snap_position(moving_name, raw_x, raw_y, rects, threshold=DEFAULT_SNAP_THRESHOLD):
    """Snap moving monitor to other monitors' edges and centers.

    rects: dict[name -> (x, y, w, h)] for all enabled non-mirrored monitors.
    Returns: (snapped_x, snapped_y, guides)
      where guides is a list of {'axis': 'x'|'y', 'pos': int, 'start': int, 'end': int, 'kind': 'edge'|'center'}.
    """
    if moving_name not in rects:
        return int(round(raw_x)), int(round(raw_y)), []

    _, _, mw, mh = rects[moving_name]
    others = {k: v for k, v in rects.items() if k != moving_name}
    if not others:
        return int(round(raw_x)), int(round(raw_y)), []

    best_dx = None
    best_x = int(round(raw_x))
    best_dy = None
    best_y = int(round(raw_y))

    for _, (ox, oy, ow, oh) in others.items():
        x_candidates = (
            ox,              # left == other.left
            ox + ow,         # left == other.right (adjacent right)
            ox - mw,         # right == other.left (adjacent left)
            ox + ow - mw,    # right == other.right
            ox + (ow - mw) / 2.0,  # center_x == other.center_x
        )
        for cand in x_candidates:
            d = abs(raw_x - cand)
            if d <= threshold and (best_dx is None or d < best_dx):
                best_dx = d
                best_x = int(round(cand))

        y_candidates = (
            oy,              # top == other.top
            oy + oh,         # top == other.bottom (adjacent below)
            oy - mh,         # bottom == other.top (adjacent above)
            oy + oh - mh,    # bottom == other.bottom
            oy + (oh - mh) / 2.0,  # center_y == other.center_y
        )
        for cand in y_candidates:
            d = abs(raw_y - cand)
            if d <= threshold and (best_dy is None or d < best_dy):
                best_dy = d
                best_y = int(round(cand))

    # Build alignment guides for the final snapped position
    guides = []
    seen_guides = set()
    m_x_edges = (best_x, best_x + mw)
    m_cx = best_x + mw / 2.0
    m_y_edges = (best_y, best_y + mh)
    m_cy = best_y + mh / 2.0

    for _, (ox, oy, ow, oh) in others.items():
        o_x_edges = (ox, ox + ow)
        o_cx = ox + ow / 2.0
        o_y_edges = (oy, oy + oh)
        o_cy = oy + oh / 2.0

        y_span_start = min(best_y, oy)
        y_span_end = max(best_y + mh, oy + oh)
        for mx in m_x_edges:
            for ox_e in o_x_edges:
                if abs(mx - ox_e) <= 1:
                    key = ("x", int(ox_e), "edge")
                    if key not in seen_guides:
                        seen_guides.add(key)
                        guides.append({"axis": "x", "pos": int(ox_e), "start": y_span_start, "end": y_span_end, "kind": "edge"})
        if abs(m_cx - o_cx) <= 1:
            key = ("x", int(round(o_cx)), "center")
            if key not in seen_guides:
                seen_guides.add(key)
                guides.append({"axis": "x", "pos": int(round(o_cx)), "start": y_span_start, "end": y_span_end, "kind": "center"})

        x_span_start = min(best_x, ox)
        x_span_end = max(best_x + mw, ox + ow)
        for my in m_y_edges:
            for oy_e in o_y_edges:
                if abs(my - oy_e) <= 1:
                    key = ("y", int(oy_e), "edge")
                    if key not in seen_guides:
                        seen_guides.add(key)
                        guides.append({"axis": "y", "pos": int(oy_e), "start": x_span_start, "end": x_span_end, "kind": "edge"})
        if abs(m_cy - o_cy) <= 1:
            key = ("y", int(round(o_cy)), "center")
            if key not in seen_guides:
                seen_guides.add(key)
                guides.append({"axis": "y", "pos": int(round(o_cy)), "start": x_span_start, "end": x_span_end, "kind": "center"})

    return best_x, best_y, guides


def detect_overlaps(rects):
    """Return list of sorted (name_a, name_b) pairs whose rectangles overlap."""
    names = sorted(rects.keys())
    overlaps = []
    for i in range(len(names)):
        ax, ay, aw, ah = rects[names[i]]
        for j in range(i + 1, len(names)):
            bx, by, bw, bh = rects[names[j]]
            if ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by:
                overlaps.append((names[i], names[j]))
    return overlaps


def normalize_positions(configs):
    """Shift all enabled non-mirrored monitors so min(x) == 0 and min(y) == 0."""
    items = list(configs.values()) if isinstance(configs, dict) else list(configs)
    active = [c for c in items if not c.get("disabled") and not c.get("mirror")]
    if not active:
        return configs
    min_x = min(int(c.get("x", 0)) for c in active)
    min_y = min(int(c.get("y", 0)) for c in active)
    if min_x != 0 or min_y != 0:
        for c in active:
            c["x"] = int(c.get("x", 0)) - min_x
            c["y"] = int(c.get("y", 0)) - min_y
            c.pop("position", None)
    return configs


# ──────────────────────────────────────────────────── hardware-set hotplug profiles ──

def monitor_hw_token(mon):
    """Stable hardware token for a connected monitor (EDID make|model|serial, fallback desc/name)."""
    make = (mon.get("make") or "").strip()
    model = (mon.get("model") or "").strip()
    serial = (mon.get("serial") or "").strip()
    if make or model or serial:
        return f"{make}|{model}|{serial}"
    desc = (mon.get("description") or "").strip()
    if desc:
        return f"desc:{desc}"
    return f"name:{mon.get('name', 'unknown')}"


def hardware_set_signature(monitors):
    """Return (short_id, sorted_tokens) uniquely identifying the connected hardware set."""
    tokens = sorted(monitor_hw_token(m) for m in monitors)
    digest = hashlib.sha256("\n".join(tokens).encode("utf-8")).hexdigest()[:12]
    return digest, tokens


def load_profiles():
    path = profiles_path()
    if not os.path.isfile(path):
        return {"version": 1, "profiles": []}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("profiles"), list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": 1, "profiles": []}


def save_profiles(data):
    atomic_write(profiles_path(), json.dumps(data, indent=2) + "\n")


def match_profile(monitors, profiles_data=None):
    """Return the saved profile matching the current connected hardware set, or None."""
    if not monitors:
        return None
    data = profiles_data if profiles_data is not None else load_profiles()
    sig_id, tokens = hardware_set_signature(monitors)
    for prof in data.get("profiles", []):
        if prof.get("id") == sig_id or sorted(prof.get("hardware_set") or []) == tokens:
            return prof
    return None


def strip_runtime_fields(cfg):
    """Keep only persistent monitor configuration fields for saving into a profile."""
    out = {
        "name": cfg["name"],
        "disabled": bool(cfg.get("disabled", False)),
        "mode": cfg.get("mode", "preferred"),
        "x": int(cfg.get("x", 0)),
        "y": int(cfg.get("y", 0)),
        "scale": cfg.get("scale", 1.0),
        "transform": int(cfg.get("transform", 0)),
        "mirror": cfg.get("mirror") or None,
        "vrr": int(cfg.get("vrr", 0)),
        "bitdepth": int(cfg.get("bitdepth", 8)),
        "cm": str(cfg.get("cm", "auto")),
    }
    out.update(sdr_fields(cfg))
    return out


def upsert_profile(name, monitors, primary=None, dry_run=False):
    sig_id, tokens = hardware_set_signature(monitors)
    prof_name = (name or "").strip() or "+".join(m["name"] for m in sorted(monitors, key=lambda x: x["name"]))
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = {
        "id": sig_id,
        "name": prof_name,
        "hardware_set": tokens,
        "primary": primary,
        "monitors": {m["name"]: strip_runtime_fields(m) for m in monitors},
        "updated_at": stamp,
    }
    if dry_run:
        return entry
    data = load_profiles()
    profiles = [p for p in data.get("profiles", []) if p.get("id") != sig_id and p.get("name") != prof_name]
    profiles.append(entry)
    profiles.sort(key=lambda p: p["name"].lower())
    data["profiles"] = profiles
    save_profiles(data)
    record_last_action(f"profile save {prof_name} ({sig_id})")
    return entry


def find_profile(identifier, profiles_data=None):
    data = profiles_data if profiles_data is not None else load_profiles()
    for prof in data.get("profiles", []):
        if prof.get("id") == identifier or prof.get("name") == identifier:
            return prof
    return None


def remove_profile(identifier, dry_run=False):
    data = load_profiles()
    target = find_profile(identifier, data)
    if not target:
        return None
    if not dry_run:
        data["profiles"] = [p for p in data["profiles"] if p.get("id") != target["id"]]
        save_profiles(data)
        record_last_action(f"profile delete {target['name']} ({target['id']})")
    return target


# ──────────────────────────────────────────────────────── live apply & safe revert ──

def apply_primary_live(primary_name):
    """Best-effort live primary selection (XWayland primary via xrandr + monitor focus)."""
    if not primary_name:
        return
    if os.environ.get("DISPLAY"):
        try:
            subprocess.run(
                ["xrandr", "--output", primary_name, "--primary"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        monitor = str(primary_name).replace("\\", "\\\\").replace('"', '\\"')
        run_hyprctl(["dispatch", f'hl.dsp.focus({{ monitor = "{monitor}" }})'], timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def is_hdr_monitor(cfg):
    return not cfg.get("disabled") and str(cfg.get("cm") or "").lower() in ("hdr", "hdredid")


def apply_configs_live(configs, primary=None, dry_run=False):
    """Apply a sequence/dict of monitor configs live via `hyprctl eval`.

    Returns list of hl.monitor(...) calls.
    """
    items = list(configs.values()) if isinstance(configs, dict) else list(configs)
    # Apply enabled non-mirrored monitors first, then mirrored, then disabled so mirror targets exist.
    items.sort(key=lambda c: (
        2 if c.get("disabled") else (1 if c.get("mirror") else 0),
        0 if primary and c["name"] == primary else 1,
        c["name"],
    ))
    calls = [format_monitor_lua(c) for c in items]
    if dry_run:
        return calls
    for call in calls:
        res = run_hyprctl(["eval", call])
        if res.returncode != 0:
            raise RuntimeError(f"hyprctl eval failed for {call}: {res.stderr.strip() or res.stdout.strip()}")
    if items:
        raw = load_monitors_raw()
        states = {m.get("name"): monitor_to_config(m, raw) for m in raw}
        if not raw:
            states = dict(read_display_lua().get("monitors") or {})
        for cfg in items:
            states[cfg["name"]] = cfg
        hdr = any(is_hdr_monitor(c) for c in states.values())
        res = run_hyprctl(["eval",
            'if type(demiarch_hdr_decorations) == "table" then demiarch_hdr_decorations.set('
            + ("true" if hdr else "false") + ") end"])
        if res.returncode != 0:
            raise RuntimeError(f"hyprctl eval failed for window decorations: {res.stderr.strip()}")
    if primary:
        apply_primary_live(primary)
    sync_xdpi()
    return calls


LAST_OUTPUT_ERROR = "refusing to leave no enabled, non-mirrored display"


def _config_items(configs):
    if isinstance(configs, dict):
        items = []
        for key, val in configs.items():
            if isinstance(val, dict):
                item = dict(val)
                item.setdefault("name", key)
                items.append(item)
        return items
    return [c for c in (configs or []) if isinstance(c, dict)]


def has_active_output(configs):
    """True if at least one monitor is enabled and not mirroring another."""
    return any(not c.get("disabled") and not c.get("mirror") for c in _config_items(configs))


def leaves_no_active_output(current, updates):
    """True if applying updates (list or name->config dict) onto current monitors would
    leave zero enabled, non-mirrored outputs."""
    merged = {}
    for c in _config_items(current):
        if c.get("name"):
            merged[c["name"]] = copy.deepcopy(c)
    for c in _config_items(updates):
        name = c.get("name")
        if not name:
            continue
        if name in merged:
            merged[name].update(copy.deepcopy(c))
        else:
            merged[name] = copy.deepcopy(c)
    if not merged:
        return False
    return not has_active_output(merged)


def effective_primary(monitors, saved=None):
    saved_data = saved if saved is not None else read_display_lua()
    names = {m["name"] for m in monitors if not m.get("disabled")}
    if saved_data.get("primary") in names:
        return saved_data["primary"]
    for m in monitors:
        if m.get("focused") and not m.get("disabled"):
            return m["name"]
    for m in monitors:
        if not m.get("disabled"):
            return m["name"]
    return None


class SafeApplyTransaction:
    """Apply monitor changes live with snapshot/commit/revert support."""

    def __init__(self, previous_monitors, new_configs, new_primary=None, action_summary="apply"):
        self.previous_monitors = copy.deepcopy(previous_monitors)
        self.new_configs = copy.deepcopy(new_configs)
        self.new_primary = new_primary
        self.action_summary = action_summary
        self.lua_path = display_lua_path()
        self.previous_lua_exists = os.path.isfile(self.lua_path)
        self.previous_lua_text = None
        if self.previous_lua_exists:
            with open(self.lua_path, encoding="utf-8") as fh:
                self.previous_lua_text = fh.read()
        self.previous_primary = parse_display_lua(self.previous_lua_text or "").get("primary")
        self.applied = False
        self.finished = False

    def apply(self):
        try:
            calls = apply_configs_live(self.new_configs, primary=self.new_primary, dry_run=False)
        except Exception:
            # A multi-monitor apply may have changed earlier outputs before failing; restore them.
            self.rollback_live()
            raise
        self.applied = True
        return calls

    def rollback_live(self):
        """Best-effort restore of the live monitor state captured before apply."""
        if not self.previous_monitors:
            return
        try:
            previous = []
            for mon in self.previous_monitors:
                mon = dict(mon)
                old = mon.pop("_sdr_previous", None)
                if old is not None:
                    for key in SDR_DEFAULTS:
                        mon.pop(key, None)
                    mon.update(old)
                previous.append(mon)
            apply_configs_live(previous, primary=self.previous_primary, dry_run=False)
        except (RuntimeError, OSError, subprocess.SubprocessError):
            pass

    def commit(self):
        if self.finished:
            return
        merged = self._merged_persisted_configs()
        write_display_lua(merged, primary=self.new_primary)
        sync_xdpi()
        record_last_action(f"{self.action_summary} (kept)")
        self.finished = True

    def revert(self):
        if self.finished:
            return
        self.rollback_live()
        if self.previous_lua_exists and self.previous_lua_text is not None:
            atomic_write(self.lua_path, self.previous_lua_text)
        elif os.path.exists(self.lua_path):
            try:
                os.unlink(self.lua_path)
            except OSError:
                pass
        sync_xdpi()
        record_last_action(f"{self.action_summary} (reverted)")
        self.finished = True

    def _merged_persisted_configs(self):
        saved = parse_display_lua(self.previous_lua_text or "")["monitors"]
        items = list(self.new_configs.values()) if isinstance(self.new_configs, dict) else list(self.new_configs)
        for cfg in items:
            saved[cfg["name"]] = strip_runtime_fields(cfg)
        return saved


# ──────────────────────────────────────────────────────────────────── CLI implementation ──

def format_status_plain(payload):
    lines = []
    for m in payload["monitors"]:
        state = "disabled" if m["disabled"] else "on"
        tags = []
        if m["name"] == payload.get("primary"):
            tags.append("primary")
        if m.get("mirror"):
            tags.append(f"mirror:{m['mirror']}")
        if int(m.get("vrr") or 0) == 1:
            tags.append("vrr:on")
        elif int(m.get("vrr") or 0) == 2:
            tags.append("vrr:fullscreen")
        if int(m.get("bitdepth") or 8) == 10:
            tags.append("10bit")
        if m.get("cm") and m["cm"] != "auto":
            tags.append(f"cm:{m['cm']}")
        tag_str = f" [{' '.join(tags)}]" if tags else ""
        if m["disabled"]:
            lines.append(f"{m['name']}\t{state}{tag_str}")
        else:
            lines.append(
                f"{m['name']}\t{state}\t{m['mode']}\t{m['x']}x{m['y']}\t"
                f"scale={fmt_scale(m['scale'])}\trot={m['transform']}{tag_str}"
            )
    if not lines:
        lines.append("monitors\tnone")
    prof = payload.get("matched_profile") or "none"
    lines.append(f"hardware_set\t{payload['hardware_set_id']}")
    lines.append(f"profile\t{prof}")
    lines.append(f"config\t{payload['config_path']}")
    lines.append(f"last\t{payload['last_action']}")
    return "\n".join(lines)


def build_status_payload():
    monitors = load_monitors()
    saved = read_display_lua()
    primary = effective_primary(monitors, saved)
    sig_id, tokens = hardware_set_signature(monitors)
    matched = match_profile(monitors)
    return {
        "monitors": [
            {
                **strip_runtime_fields(m),
                "description": m["description"],
                "make": m["make"],
                "model": m["model"],
                "serial": m["serial"],
                "supports_hdr": m["supports_hdr"],
                "primary": m["name"] == primary,
            }
            for m in monitors
        ],
        "primary": primary,
        "hardware_set_id": sig_id,
        "hardware_set": tokens,
        "matched_profile": matched["name"] if matched else None,
        "config_path": display_lua_path(),
        "config_exists": os.path.isfile(display_lua_path()),
        "last_action": read_last_action(),
    }


def cli_confirm_countdown(seconds):
    """Terminal countdown confirmation for interactive CLI apply. Returns True to keep."""
    if seconds <= 0:
        return True
    if os.environ.get("DEMIARCH_DISPLAY_AUTO_CONFIRM") == "1":
        return True
    if os.environ.get("DEMIARCH_DISPLAY_AUTO_CONFIRM") == "0":
        return False
    if not sys.stdin.isatty():
        return False
    deadline = time.monotonic() + seconds
    print(f"Keep these display settings? [y/N] (reverting in {seconds}s): ", end="", flush=True)
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            print("\nTimed out; reverting.")
            return False
        ready, _, _ = select.select([sys.stdin], [], [], min(0.5, rem))
        if ready:
            ans = sys.stdin.readline().strip().lower()
            return ans in ("y", "yes", "k", "keep")


def run_safe_cli_apply(monitors, updated_configs, primary, summary, dry_run=False, no_confirm=True):
    if leaves_no_active_output(monitors, updated_configs):
        print(f"displays.py: {LAST_OUTPUT_ERROR}", file=sys.stderr)
        return 1

    calls = apply_configs_live(updated_configs, primary=primary, dry_run=True)
    if dry_run:
        print(f"dry-run: {summary}")
        for c in calls:
            print(f"  eval {c}")
        if primary:
            print(f"  primary {primary}")
        print(f"  write {display_lua_path()}")
        return 0

    tx = SafeApplyTransaction(monitors, updated_configs, new_primary=primary, action_summary=summary)

    def _on_signal(_signum, _frame):
        tx.revert()
        sys.exit(130)

    old_int = signal.signal(signal.SIGINT, _on_signal)
    old_term = signal.signal(signal.SIGTERM, _on_signal)
    try:
        tx.apply()
        if no_confirm or cli_confirm_countdown(confirm_seconds()):
            tx.commit()
            print(f"applied: {summary}")
            return 0
        tx.revert()
        print(f"reverted: {summary}")
        return 0
    except Exception:
        if tx.applied and not tx.finished:
            tx.revert()
        raise
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)


def find_monitor_or_die(monitors, name):
    for m in monitors:
        if m["name"] == name:
            return m
    print(f"displays.py: monitor '{name}' not found", file=sys.stderr)
    sys.exit(1)


def cmd_status(args):
    payload = build_status_payload()
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(format_status_plain(payload))
    return 0


def cmd_list(_args):
    monitors = load_monitors()
    for m in monitors:
        if m["disabled"]:
            continue
        print(f"{m['name']}\t{m['mode']}\t{fmt_scale(m['scale'])}\t{m['description']}")
    return 0


def cmd_resolutions(args):
    monitors = load_monitors()
    mon = find_monitor_or_die(monitors, args.name)
    for res in available_resolutions(mon):
        print(res)
    return 0


def cmd_rates(args):
    monitors = load_monitors()
    mon = find_monitor_or_die(monitors, args.name)
    for rate in available_rates(mon, args.resolution):
        print(rate)
    return 0


def cmd_set(args):
    monitors = load_monitors()
    target = copy.deepcopy(find_monitor_or_die(monitors, args.name))
    saved = read_display_lua()
    primary = effective_primary(monitors, saved)

    if args.enable and args.disable:
        print("displays.py: cannot pass both --enable and --disable", file=sys.stderr)
        return 1
    if args.enable:
        target["disabled"] = False
    if args.disable:
        target["disabled"] = True

    if args.mode:
        target["mode"] = args.mode
    elif args.resolution or args.rate:
        cur = parse_mode_string(target["mode"])
        w_h = args.resolution or (f"{cur[0]}x{cur[1]}" if cur else None)
        if not w_h:
            print("displays.py: --resolution is required when current mode is unknown", file=sys.stderr)
            return 1
        if args.rate:
            rate = fmt_rate(args.rate)
        else:
            rates = available_rates(target, w_h)
            rate = rates[0] if rates else (fmt_rate(cur[2]) if cur else "60.00")
        target["mode"] = f"{w_h}@{rate}"

    if args.scale is not None:
        target["scale"] = "auto" if args.scale.lower() == "auto" else float(args.scale)
    if args.position is not None:
        pos = parse_position_string(args.position)
        if pos:
            target["x"], target["y"] = pos
            target.pop("position", None)
        elif args.position.startswith("auto"):
            target["position"] = args.position
        else:
            print(f"displays.py: invalid position '{args.position}' (expected XxY or auto)", file=sys.stderr)
            return 1
    if args.transform is not None:
        target["transform"] = normalize_transform(args.transform)
    if args.vrr is not None:
        target["vrr"] = normalize_vrr(args.vrr)
    if args.bitdepth is not None:
        target["bitdepth"] = normalize_bitdepth(args.bitdepth)
    if args.cm is not None:
        target["cm"] = normalize_cm(args.cm)
    if args.hdr is not None:
        if args.hdr == "on":
            target["cm"] = "hdr"
            target["bitdepth"] = 10
        else:
            if target.get("cm") in ("hdr", "hdredid"):
                target["cm"] = "auto"
    sdr_args = {
        "sdrbrightness": getattr(args, "sdr_brightness", None),
        "sdrsaturation": getattr(args, "sdr_saturation", None),
        "sdr_eotf": getattr(args, "sdr_eotf", None),
    }
    sdr_args = {k: v for k, v in sdr_args.items() if v is not None}
    if sdr_args:
        if not is_hdr(target):
            print("displays.py: SDR options require HDR; add --hdr on or --cm hdr/hdredid", file=sys.stderr)
            return 1
        for key, value in sdr_args.items():
            target[key] = normalize_sdr(key, value, strict=True)
    if not is_hdr(target):
        for key in SDR_DEFAULTS:
            target.pop(key, None)
    if is_hdr(target):
        for key, default in SDR_DEFAULTS.items():
            target.setdefault(key, default)
    if args.mirror is not None:
        if args.mirror.lower() in ("none", "off", ""):
            target["mirror"] = None
        else:
            if args.mirror == target["name"]:
                print("displays.py: a monitor cannot mirror itself", file=sys.stderr)
                return 1
            find_monitor_or_die(monitors, args.mirror)
            target["mirror"] = args.mirror
    if args.primary:
        primary = target["name"]

    summary = f"set {target['name']} mode={target['mode']} scale={fmt_scale(target['scale'])}"
    return run_safe_cli_apply(
        monitors, [target], primary, summary,
        dry_run=args.dry_run,
        no_confirm=args.no_confirm,
    )


def cmd_apply(args):
    monitors = load_monitors()
    target = copy.deepcopy(find_monitor_or_die(monitors, args.name))
    saved = read_display_lua()
    primary = effective_primary(monitors, saved)
    target["disabled"] = False
    target["mode"] = args.mode
    target["scale"] = "auto" if args.scale.lower() == "auto" else float(args.scale)
    summary = f"apply {target['name']} {target['mode']} scale={fmt_scale(target['scale'])}"
    return run_safe_cli_apply(
        monitors, [target], primary, summary,
        dry_run=args.dry_run,
        no_confirm=args.no_confirm,
    )


def cmd_toggle(args, disable):
    monitors = load_monitors()
    target = copy.deepcopy(find_monitor_or_die(monitors, args.name))
    saved = read_display_lua()
    primary = effective_primary(monitors, saved)
    target["disabled"] = disable
    action = "disable" if disable else "enable"
    return run_safe_cli_apply(
        monitors, [target], primary, f"{action} {target['name']}",
        dry_run=args.dry_run, no_confirm=True,
    )


def cmd_primary(args):
    monitors = load_monitors()
    target = find_monitor_or_die(monitors, args.name)
    if target["disabled"]:
        print(f"displays.py: cannot set disabled monitor '{args.name}' as primary", file=sys.stderr)
        return 1
    if args.dry_run:
        print(f"dry-run: primary {args.name}")
        print(f"  write {display_lua_path()}")
        return 0
    saved = read_display_lua()
    merged = saved["monitors"]
    if args.name not in merged:
        merged[args.name] = strip_runtime_fields(target)
    apply_primary_live(args.name)
    write_display_lua(merged, primary=args.name)
    sync_xdpi()
    record_last_action(f"primary {args.name}")
    print(f"primary: {args.name}")
    return 0


def cmd_mirror(args):
    monitors = load_monitors()
    target = copy.deepcopy(find_monitor_or_die(monitors, args.name))
    if args.source == target["name"]:
        print("displays.py: a monitor cannot mirror itself", file=sys.stderr)
        return 1
    find_monitor_or_die(monitors, args.source)
    target["disabled"] = False
    target["mirror"] = args.source
    saved = read_display_lua()
    primary = effective_primary(monitors, saved)
    return run_safe_cli_apply(
        monitors, [target], primary, f"mirror {target['name']} -> {args.source}",
        dry_run=args.dry_run, no_confirm=True,
    )


def cmd_extend(args):
    monitors = load_monitors()
    target = copy.deepcopy(find_monitor_or_die(monitors, args.name))
    target["disabled"] = False
    target["mirror"] = None
    saved = read_display_lua()
    primary = effective_primary(monitors, saved)
    return run_safe_cli_apply(
        monitors, [target], primary, f"extend {target['name']}",
        dry_run=args.dry_run, no_confirm=True,
    )


def cmd_arrange(args):
    monitors = load_monitors()
    by_name = {m["name"]: copy.deepcopy(m) for m in monitors}
    updated = {}
    for spec in args.specs:
        if "=" not in spec:
            print(f"displays.py: invalid arrange spec '{spec}' (expected NAME=XxY)", file=sys.stderr)
            return 1
        name, pos_str = spec.split("=", 1)
        if name not in by_name:
            print(f"displays.py: monitor '{name}' not found", file=sys.stderr)
            return 1
        pos = parse_position_string(pos_str)
        if not pos:
            print(f"displays.py: invalid position '{pos_str}' for '{name}' (expected XxY)", file=sys.stderr)
            return 1
        by_name[name]["x"], by_name[name]["y"] = pos
        by_name[name]["mirror"] = None
        updated[name] = by_name[name]
    if args.normalize:
        normalize_positions(by_name)
        updated = by_name
    saved = read_display_lua()
    primary = effective_primary(monitors, saved)
    summary = "arrange " + " ".join(f"{n}={c['x']}x{c['y']}" for n, c in sorted(updated.items()))
    return run_safe_cli_apply(
        monitors, updated, primary, summary,
        dry_run=args.dry_run, no_confirm=True,
    )


def cmd_reset(args):
    path = display_lua_path()
    saved = read_display_lua()
    target = args.name
    if args.dry_run:
        if target:
            print(f"dry-run: remove {target} from {path} and reload Hyprland")
        else:
            print(f"dry-run: remove {path} and reload Hyprland")
        return 0

    prev_exists = os.path.isfile(path)
    prev_text = None
    if prev_exists:
        with open(path, encoding="utf-8") as fh:
            prev_text = fh.read()

    def _restore():
        if prev_exists and prev_text is not None:
            atomic_write(path, prev_text)
        elif os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            run_hyprctl(["reload"])
        except (OSError, subprocess.SubprocessError):
            pass
        sync_xdpi()

    def _on_signal(_signum, _frame):
        _restore()
        sys.exit(130)

    old_int = signal.signal(signal.SIGINT, _on_signal)
    old_term = signal.signal(signal.SIGTERM, _on_signal)
    try:
        if target:
            saved["monitors"].pop(target, None)
            primary = None if saved.get("primary") == target else saved.get("primary")
            write_display_lua(saved["monitors"], primary=primary)
        else:
            if os.path.exists(path):
                os.unlink(path)
        run_hyprctl(["reload"])
        sync_xdpi()

        if args.no_confirm or cli_confirm_countdown(confirm_seconds()):
            record_last_action(f"reset {target or 'all'} (kept)")
            print(f"reset: {target or 'all'}")
            return 0
        _restore()
        record_last_action(f"reset {target or 'all'} (reverted)")
        print(f"reverted reset: {target or 'all'}")
        return 0
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)


def cmd_profiles(args):
    sub = args.profile_cmd or "list"
    monitors = load_monitors()
    data = load_profiles()
    matched = match_profile(monitors, data)
    matched_id = matched["id"] if matched else None

    if sub == "list":
        if args.json:
            out = [
                {**p, "active_hardware": p.get("id") == matched_id}
                for p in data.get("profiles", [])
            ]
            print(json.dumps(out, indent=2))
            return 0
        if not data.get("profiles"):
            print("none")
            return 0
        for p in data["profiles"]:
            mark = "*" if p.get("id") == matched_id else " "
            outs = ",".join(sorted((p.get("monitors") or {}).keys()))
            print(f"{mark}\t{p['id']}\t{p['name']}\t{outs}")
        return 0

    if sub == "match":
        if args.json:
            print(json.dumps(matched, indent=2))
        else:
            print(f"{matched['id']}\t{matched['name']}" if matched else "none")
        return 0

    if sub == "save":
        if not monitors:
            print("displays.py: no monitors connected", file=sys.stderr)
            return 1
        saved = read_display_lua()
        primary = effective_primary(monitors, saved)
        entry = upsert_profile(args.target, monitors, primary=primary, dry_run=args.dry_run)
        if args.dry_run:
            print(f"dry-run: save profile '{entry['name']}' ({entry['id']})")
        else:
            print(f"saved profile: {entry['name']} ({entry['id']})")
        return 0

    if sub == "apply":
        prof = find_profile(args.target, data) if args.target else matched
        if not prof:
            print(f"displays.py: profile '{args.target or 'matching current hardware'}' not found", file=sys.stderr)
            return 1
        prof_monitors = prof.get("monitors") or {}
        return run_safe_cli_apply(
            monitors,
            prof_monitors,
            prof.get("primary"),
            f"profile apply {prof['name']} ({prof['id']})",
            dry_run=args.dry_run,
            no_confirm=True,
        )

    if sub == "delete":
        if not args.target:
            print("displays.py: profile name or id required", file=sys.stderr)
            return 1
        removed = remove_profile(args.target, dry_run=args.dry_run)
        if not removed:
            print(f"displays.py: profile '{args.target}' not found", file=sys.stderr)
            return 1
        prefix = "dry-run: delete" if args.dry_run else "deleted"
        print(f"{prefix} profile: {removed['name']} ({removed['id']})")
        return 0

    print(f"displays.py: unknown profiles subcommand '{sub}'", file=sys.stderr)
    return 1


def cmd_hotplug(args):
    sub = args.hotplug_cmd or "apply"
    if sub == "apply":
        monitors = load_monitors()
        matched = match_profile(monitors)
        if not matched:
            print("hotplug: no matching profile")
            return 0
        return run_safe_cli_apply(
            monitors,
            matched.get("monitors") or {},
            matched.get("primary"),
            f"hotplug apply {matched['name']} ({matched['id']})",
            dry_run=args.dry_run,
            no_confirm=True,
        )
    if sub == "watch":
        return run_hotplug_watcher()
    print(f"displays.py: unknown hotplug subcommand '{sub}'", file=sys.stderr)
    return 1


def run_hotplug_watcher():
    """Listen on Hyprland's event socket (.socket2.sock) and auto-apply saved profiles."""
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not sig:
        return 0
    lock_path = os.path.join(runtime_dir(), f"demiarch-displays-hotplug.{os.getuid()}.lock")
    lock_fh = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0

    sock_path = os.path.join(runtime_dir(), "hypr", sig, ".socket2.sock")
    if not os.path.exists(sock_path):
        return 0

    stop = False

    def _stop(_sig, _frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    last_sig_applied = None
    while not stop:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.connect(sock_path)
                sock.settimeout(1.0)
                buf = ""
                pending_deadline = None
                while not stop:
                    try:
                        chunk = sock.recv(4096)
                        if not chunk:
                            break
                        buf += chunk.decode("utf-8", errors="ignore")
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            if line.startswith(("monitoradded>>", "monitoraddedv2>>", "monitorremoved>>")):
                                pending_deadline = time.monotonic() + 0.6
                    except socket.timeout:
                        pass
                    if pending_deadline is not None and time.monotonic() >= pending_deadline:
                        pending_deadline = None
                        monitors = load_monitors()
                        cur_sig, _ = hardware_set_signature(monitors)
                        if cur_sig != last_sig_applied:
                            matched = match_profile(monitors)
                            if matched and leaves_no_active_output(monitors, matched.get("monitors") or {}):
                                record_last_action(
                                    f"hotplug refused {matched['name']} ({matched['id']}): {LAST_OUTPUT_ERROR}"
                                )
                                last_sig_applied = cur_sig
                            elif matched:
                                try:
                                    apply_configs_live(matched.get("monitors") or {}, primary=matched.get("primary"))
                                    write_display_lua(matched.get("monitors") or {}, primary=matched.get("primary"))
                                    record_last_action(f"hotplug auto-apply {matched['name']} ({matched['id']})")
                                    last_sig_applied = cur_sig
                                except RuntimeError:
                                    pass
        except OSError:
            if not stop:
                time.sleep(2.0)
    return 0


def build_identify_plan(monitors, seconds=3):
    plan = []
    idx = 1
    for m in monitors:
        if m.get("disabled"):
            continue
        lw, lh = logical_size(m)
        plan.append({
            "index": idx,
            "name": m["name"],
            "model": m.get("model") or m.get("description") or m["name"],
            "mode": m["mode"],
            "x": int(m.get("x", 0)),
            "y": int(m.get("y", 0)),
            "logical_width": lw,
            "logical_height": lh,
            "seconds": seconds,
        })
        idx += 1
    return plan


def cmd_identify(args):
    monitors = load_monitors()
    plan = build_identify_plan(monitors, seconds=args.seconds)
    if args.dry_run:
        for item in plan:
            print(
                f"identify\t{item['index']}\t{item['name']}\t{item['mode']}\t"
                f"{item['x']}x{item['y']}\t{item['seconds']}s\t{item['model']}"
            )
        if not plan:
            print("identify\tnone")
        return 0
    return show_identify_overlays(plan)


# ─────────────────────────────────────────────────────────────────────────── GTK3 GUI ──

def extra_displays_css(pal):
    return f"""
.displays-canvas-frame {{
  background-color: {pal["surface"]};
  border: 2px solid alpha({pal["primary"]}, 0.30);
  border-radius: 10px;
}}
.displays-countdown {{
  background-color: alpha({pal["primary"]}, 0.16);
  border: 2px solid {pal["primary"]};
  border-radius: 10px;
  padding: 10px 14px;
}}
.displays-countdown .countdown-text {{
  color: {pal["text"]};
  font-weight: bold;
}}
.displays-section-title {{
  color: {pal["primary"]};
  font-weight: bold;
  font-size: 11pt;
}}
.displays-muted {{
  color: {pal["muted"]};
  font-size: 9.5pt;
}}
.displays-pill {{
  background-color: alpha({pal["primary"]}, 0.14);
  color: {pal["primary"]};
  border: 1px solid alpha({pal["primary"]}, 0.35);
  border-radius: 7px;
  padding: 2px 8px;
  font-size: 9.5pt;
}}
.displays-pill.disabled-mon {{
  background-color: alpha({pal["muted"]}, 0.14);
  color: {pal["muted"]};
  border-color: alpha({pal["muted"]}, 0.35);
}}
window.displays-identify-overlay {{
  background-color: transparent;
}}
.displays-identify-card {{
  background-color: alpha({pal["surface"]}, 0.92);
  border: 3px solid {pal["primary"]};
  border-radius: 14px;
  padding: 18px 26px;
}}
.displays-identify-index {{
  color: {pal["primary"]};
  font-size: 32pt;
  font-weight: bold;
}}
.displays-identify-name {{
  color: {pal["text"]};
  font-size: 16pt;
  font-weight: bold;
}}
.displays-identify-meta {{
  color: {pal["muted"]};
  font-size: 10pt;
}}
"""


def hex_to_rgb(color_hex):
    h = color_hex.lstrip("#")
    if len(h) == 6:
        return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    return 0.75, 0.75, 1.0


def show_identify_overlays(plan, standalone=True):
    """Display per-monitor Identify badges using GtkLayerShell when available."""
    if not plan:
        return 0
    try:
        import demiarch_gtk as dg
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
    except Exception as err:
        print(f"displays.py: GTK3 unavailable for identify overlays ({err})", file=sys.stderr)
        for item in plan:
            notify(f"Display {item['index']}: {item['name']}", f"{item['model']} ({item['mode']})")
        return 0

    layer_shell = None
    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell
        if GtkLayerShell.is_supported():
            layer_shell = GtkLayerShell
    except Exception:
        layer_shell = None

    if standalone:
        dg.init()
    pal = dg.palette()
    dg.add_extra_css(extra_displays_css(pal))

    display = Gdk.Display.get_default()
    screen = Gdk.Screen.get_default()
    gdk_monitors = []
    if display is not None:
        for i in range(display.get_n_monitors()):
            gdk_monitors.append(display.get_monitor(i))

    windows = []
    for idx, item in enumerate(plan):
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.get_style_context().add_class("displays-identify-overlay")
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_accept_focus(False)
        if screen is not None:
            visual = screen.get_rgba_visual()
            if visual is not None:
                win.set_visual(visual)
                win.set_app_paintable(True)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.get_style_context().add_class("displays-identify-card")
        lbl_idx = Gtk.Label(label=str(item["index"]))
        lbl_idx.get_style_context().add_class("displays-identify-index")
        lbl_name = Gtk.Label(label=item["name"])
        lbl_name.get_style_context().add_class("displays-identify-name")
        lbl_meta = Gtk.Label(label=f"{item['model']}  •  {item['mode']}")
        lbl_meta.get_style_context().add_class("displays-identify-meta")
        card.pack_start(lbl_idx, False, False, 0)
        card.pack_start(lbl_name, False, False, 0)
        card.pack_start(lbl_meta, False, False, 0)
        win.add(card)

        if layer_shell is not None:
            layer_shell.init_for_window(win)
            layer_shell.set_namespace(win, IDENTIFY_NAMESPACE)
            layer_shell.set_layer(win, layer_shell.Layer.OVERLAY)
            layer_shell.set_keyboard_mode(win, layer_shell.KeyboardMode.NONE)
            layer_shell.set_exclusive_zone(win, -1)
            matched_gdk = None
            for gm in gdk_monitors:
                geo = gm.get_geometry()
                if geo.x == item["x"] and geo.y == item["y"]:
                    matched_gdk = gm
                    break
            if matched_gdk is None and idx < len(gdk_monitors):
                matched_gdk = gdk_monitors[idx]
            if matched_gdk is not None:
                layer_shell.set_monitor(win, matched_gdk)

        win.show_all()
        windows.append(win)

    duration_ms = max(500, int(plan[0]["seconds"] * 1000))

    def _close_all():
        for w in windows:
            w.destroy()
        if standalone:
            Gtk.main_quit()
        return False

    GLib.timeout_add(duration_ms, _close_all)
    if standalone:
        Gtk.main()
    return 0


def run_gui(host=None):
    try:
        import demiarch_gtk as dg
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
    except Exception as err:
        print(f"displays.py: GTK3 is not available ({err}); use CLI commands instead", file=sys.stderr)
        return 1

    # The combined Settings window (#661) embeds this panel as a page and keeps no lock,
    # so the standalone window can still open beside it.
    if host is None:
        lock_path = os.path.join(runtime_dir(), f"demiarch-displays-gui.{os.getuid()}.lock")
        lock_fh = open(lock_path, "w", encoding="utf-8")
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0

    if host is None:
        dg.init()
    pal = dg.palette()
    dg.add_extra_css(extra_displays_css(pal))

    class MonitorCanvas(Gtk.DrawingArea):
        def __init__(self, app_win):
            super().__init__()
            self.app_win = app_win
            self.set_size_request(480, 220)
            self.set_can_focus(True)
            self.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.KEY_PRESS_MASK
            )
            self.snap_enabled = True
            self.dragging = None
            self.drag_offset = (0.0, 0.0)
            self.guides = []
            self._view_scale = 0.1
            self._view_origin = (0.0, 0.0)
            self._rects = {}

            self.connect("draw", self.on_draw)
            self.connect("button-press-event", self.on_button_press)
            self.connect("motion-notify-event", self.on_motion)
            self.connect("button-release-event", self.on_button_release)
            self.connect("key-press-event", self.on_key_press)
            # Monitors on the canvas can be clicked and dragged (#533).
            dg.set_pointer_cursor(self)

        def _compute_rects(self):
            rects = {}
            for name, cfg in self.app_win.draft.items():
                if cfg.get("disabled") or cfg.get("mirror"):
                    continue
                lw, lh = logical_size(cfg)
                rects[name] = (int(cfg.get("x", 0)), int(cfg.get("y", 0)), lw, lh)
            return rects

        def _compute_view(self, width, height, rects):
            if not rects:
                self._view_scale = 0.1
                self._view_origin = (width / 2.0, height / 2.0)
                return
            min_x = min(r[0] for r in rects.values())
            min_y = min(r[1] for r in rects.values())
            max_x = max(r[0] + r[2] for r in rects.values())
            max_y = max(r[1] + r[3] for r in rects.values())
            span_w = max(1, max_x - min_x)
            span_h = max(1, max_y - min_y)
            pad = 36.0
            sx = max(0.02, (width - 2 * pad) / span_w)
            sy = max(0.02, (height - 2 * pad) / span_h)
            scale = min(sx, sy, 0.22)
            ox = (width - span_w * scale) / 2.0 - min_x * scale
            oy = (height - span_h * scale) / 2.0 - min_y * scale
            self._view_scale = scale
            self._view_origin = (ox, oy)

        def _to_canvas(self, x, y):
            return self._view_origin[0] + x * self._view_scale, self._view_origin[1] + y * self._view_scale

        def _to_layout(self, cx, cy):
            return (cx - self._view_origin[0]) / self._view_scale, (cy - self._view_origin[1]) / self._view_scale

        def on_draw(self, _widget, cr):
            alloc = self.get_allocation()
            w, h = alloc.width, alloc.height
            p = dg.palette()
            surf = hex_to_rgb(p["surface"])
            cont = hex_to_rgb(p["container"])
            prim = hex_to_rgb(p["primary"])
            tert = hex_to_rgb(p["tertiary"])
            text = hex_to_rgb(p["text"])
            muted = hex_to_rgb(p["muted"])
            urgent = hex_to_rgb(p["urgent"])

            # Background + subtle dot grid
            cr.set_source_rgb(*surf)
            cr.rectangle(0, 0, w, h)
            cr.fill()

            cr.set_source_rgba(prim[0], prim[1], prim[2], 0.12)
            step = 24
            for gx in range(step, w, step):
                for gy in range(step, h, step):
                    cr.arc(gx, gy, 1.0, 0, 2 * math.pi)
                    cr.fill()

            rects = self._compute_rects()
            self._rects = rects
            self._compute_view(w, h, rects)
            overlaps = {n for pair in detect_overlaps(rects) for n in pair}

            if not rects:
                cr.set_source_rgb(*muted)
                cr.select_font_face("Sans", 0, 0)
                cr.set_font_size(13)
                msg = "No active monitors detected"
                ext = cr.text_extents(msg)
                cr.move_to((w - ext.width) / 2.0, (h + ext.height) / 2.0)
                cr.show_text(msg)
                return False

            # Draw alignment guides
            for g in self.guides:
                cr.save()
                cr.set_dash([5.0, 4.0])
                cr.set_line_width(1.5)
                if g["kind"] == "center":
                    cr.set_source_rgba(tert[0], tert[1], tert[2], 0.9)
                else:
                    cr.set_source_rgba(prim[0], prim[1], prim[2], 0.9)
                if g["axis"] == "x":
                    x1, y1 = self._to_canvas(g["pos"], g["start"])
                    x2, y2 = self._to_canvas(g["pos"], g["end"])
                else:
                    x1, y1 = self._to_canvas(g["start"], g["pos"])
                    x2, y2 = self._to_canvas(g["end"], g["pos"])
                cr.move_to(x1, y1)
                cr.line_to(x2, y2)
                cr.stroke()
                cr.restore()

            # Draw monitor rectangles
            names = sorted(rects.keys())
            for idx, name in enumerate(names, start=1):
                rx, ry, rw, rh = rects[name]
                cx, cy = self._to_canvas(rx, ry)
                cw = rw * self._view_scale
                ch = rh * self._view_scale
                selected = (name == self.app_win.selected_name)
                is_primary = (name == self.app_win.draft_primary)
                cfg = self.app_win.draft[name]

                cr.set_source_rgba(cont[0], cont[1], cont[2], 0.95)
                cr.rectangle(cx + 1, cy + 1, max(8, cw - 2), max(8, ch - 2))
                cr.fill()

                if name in overlaps:
                    cr.set_source_rgba(urgent[0], urgent[1], urgent[2], 0.22)
                    cr.rectangle(cx + 1, cy + 1, max(8, cw - 2), max(8, ch - 2))
                    cr.fill()

                if selected:
                    cr.set_source_rgb(*prim)
                    cr.set_line_width(3.0)
                else:
                    cr.set_source_rgba(prim[0], prim[1], prim[2], 0.40)
                    cr.set_line_width(1.6)
                cr.rectangle(cx + 1.5, cy + 1.5, max(8, cw - 3), max(8, ch - 3))
                cr.stroke()

                # Labels inside monitor box
                cr.select_font_face("Sans", 0, 1)
                cr.set_font_size(12)
                title = f"{idx}. {name}" + (" ★" if is_primary else "")
                cr.set_source_rgb(*(prim if selected else text))
                ext = cr.text_extents(title)
                cr.move_to(cx + (cw - ext.width) / 2.0, cy + ch / 2.0 - 4)
                cr.show_text(title)

                cr.select_font_face("Sans", 0, 0)
                cr.set_font_size(10)
                cr.set_source_rgb(*muted)
                sub = f"{cfg['mode']}  ({fmt_scale(cfg['scale'])}x)"
                ext2 = cr.text_extents(sub)
                if ext2.width < cw - 8:
                    cr.move_to(cx + (cw - ext2.width) / 2.0, cy + ch / 2.0 + 13)
                    cr.show_text(sub)

                # Show mirrored dependents badge if any monitor mirrors this one
                mirrors = [n for n, c in self.app_win.draft.items() if not c.get("disabled") and c.get("mirror") == name]
                if mirrors:
                    badge = "Mirrored: " + ", ".join(sorted(mirrors))
                    cr.set_source_rgb(*tert)
                    ext3 = cr.text_extents(badge)
                    if ext3.width < cw - 8:
                        cr.move_to(cx + (cw - ext3.width) / 2.0, cy + ch / 2.0 + 28)
                        cr.show_text(badge)
            return False

        def _hit_test(self, cx, cy):
            for name in reversed(sorted(self._rects.keys())):
                rx, ry, rw, rh = self._rects[name]
                x1, y1 = self._to_canvas(rx, ry)
                x2, y2 = self._to_canvas(rx + rw, ry + rh)
                if x1 <= cx <= x2 and y1 <= cy <= y2:
                    return name
            return None

        def on_button_press(self, _widget, event):
            if event.button != 1:
                return False
            self.grab_focus()
            hit = self._hit_test(event.x, event.y)
            if hit:
                self.app_win.select_monitor(hit)
                lx, ly = self._to_layout(event.x, event.y)
                rx, ry, _, _ = self._rects[hit]
                self.dragging = hit
                self.drag_offset = (lx - rx, ly - ry)
                self.guides = []
                self.queue_draw()
            return True

        def on_motion(self, _widget, event):
            if not self.dragging:
                return False
            lx, ly = self._to_layout(event.x, event.y)
            raw_x = lx - self.drag_offset[0]
            raw_y = ly - self.drag_offset[1]
            rects = self._compute_rects()
            if self.snap_enabled:
                nx, ny, guides = snap_position(self.dragging, raw_x, raw_y, rects)
            else:
                nx, ny, guides = int(round(raw_x)), int(round(raw_y)), []
            self.guides = guides
            cfg = self.app_win.draft[self.dragging]
            if cfg["x"] != nx or cfg["y"] != ny:
                cfg["x"] = nx
                cfg["y"] = ny
                self.app_win.sync_position_spins()
                self.app_win.update_dirty_state()
            self.queue_draw()
            return True

        def on_button_release(self, _widget, _event):
            if self.dragging:
                self.dragging = None
                self.guides = []
                self.queue_draw()
            return True

        def on_key_press(self, _widget, event):
            name = self.app_win.selected_name
            if not name or name not in self.app_win.draft:
                return False
            cfg = self.app_win.draft[name]
            if cfg.get("disabled") or cfg.get("mirror"):
                return False
            step = 10 if (event.state & Gdk.ModifierType.SHIFT_MASK) else 40
            dx = dy = 0
            if event.keyval == Gdk.KEY_Left:
                dx = -step
            elif event.keyval == Gdk.KEY_Right:
                dx = step
            elif event.keyval == Gdk.KEY_Up:
                dy = -step
            elif event.keyval == Gdk.KEY_Down:
                dy = step
            else:
                return False
            cfg["x"] += dx
            cfg["y"] += dy
            self.app_win.sync_position_spins()
            self.app_win.update_dirty_state()
            self.queue_draw()
            return True

    class DisplaysWindow:
        def __init__(self, host=None):
            # host: an EmbeddedSettingsPage of the combined Settings window (#661).
            self.embedded = host is not None
            self.win = host if self.embedded else dg.SettingsWindow("Displays", 1020, 700)
            self.live_monitors = []
            self.draft = {}
            self.draft_primary = None
            self.selected_name = None
            self._updating_ui = False
            self._tx = None
            self._countdown_id = None
            self._countdown_left = 0
            self._confirm_popup = None

            # Header actions
            self.identify_btn = Gtk.Button(label="Identify")
            self.identify_btn.connect("clicked", self.on_identify)
            self.win.header.pack_end(self.identify_btn)

            self.profiles_btn = Gtk.MenuButton(label="Profiles")
            self.profiles_popover = Gtk.Popover()
            self.profiles_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, border_width=10)
            self.profiles_popover.add(self.profiles_box)
            self.profiles_btn.set_popover(self.profiles_popover)
            self.profiles_btn.connect("clicked", lambda *_: self.rebuild_profiles_popover())
            self.win.header.pack_end(self.profiles_btn)

            self.reset_btn = Gtk.Button(label="Reset")
            self.reset_btn.set_tooltip_text("Reset saved display overrides back to hardware defaults")
            self.reset_btn.connect("clicked", self.on_reset_all)
            self.win.header.pack_start(self.reset_btn)

            # Arrangement canvas card
            canvas_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            canvas_card.get_style_context().add_class("demiarch-card")
            canvas_head = Gtk.Box(spacing=8)
            lbl_arr = Gtk.Label(label="Arrangement", xalign=0)
            lbl_arr.get_style_context().add_class("displays-section-title")
            self.snap_check = Gtk.CheckButton(label="Snap edges")
            self.snap_check.set_active(True)
            self.snap_check.connect("toggled", self.on_snap_toggled)
            norm_btn = Gtk.Button(label="Normalize")
            norm_btn.connect("clicked", self.on_normalize)
            canvas_head.pack_start(lbl_arr, True, True, 0)
            canvas_head.pack_end(norm_btn, False, False, 0)
            canvas_head.pack_end(self.snap_check, False, False, 0)
            canvas_card.pack_start(canvas_head, False, False, 0)

            frame = Gtk.Box()
            frame.get_style_context().add_class("displays-canvas-frame")
            self.canvas = MonitorCanvas(self)
            frame.pack_start(self.canvas, True, True, 0)
            canvas_card.pack_start(frame, True, True, 0)

            # Monitor selector pill strip (includes disabled & mirrored outputs)
            self.selector_strip = Gtk.Box(spacing=6)
            canvas_card.pack_start(self.selector_strip, False, False, 0)
            if not self.embedded:
                self.win.content.pack_start(canvas_card, False, False, 0)

            # Inspector card inside ScrolledWindow
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            insp_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            insp_card.get_style_context().add_class("demiarch-card")

            insp_head = Gtk.Box(spacing=10)
            self.mon_title = Gtk.Label(label="Monitor", xalign=0)
            self.mon_title.get_style_context().add_class("displays-section-title")
            self.mon_subtitle = Gtk.Label(label="", xalign=0)
            self.mon_subtitle.get_style_context().add_class("displays-muted")
            title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            title_box.pack_start(self.mon_title, False, False, 0)
            title_box.pack_start(self.mon_subtitle, False, False, 0)

            self.enable_switch = Gtk.Switch()
            self.enable_switch.set_valign(Gtk.Align.CENTER)
            self.enable_switch.connect("notify::active", self.on_enable_toggled)
            self.primary_btn = Gtk.Button(label="Set as primary")
            self.primary_btn.connect("clicked", self.on_set_primary)
            insp_head.pack_start(title_box, True, True, 0)
            insp_head.pack_end(self.enable_switch, False, False, 0)
            insp_head.pack_end(Gtk.Label(label="Enabled"), False, False, 0)
            insp_head.pack_end(self.primary_btn, False, False, 0)
            insp_card.pack_start(insp_head, False, False, 0)

            # Two label/control grids side by side, each taking half the width. A single
            # four-column homogeneous grid gave every column the width of the widest one
            # (the X/Y position spins), which made the window wider than a 1280px screen (#609).
            grid = Gtk.Box(spacing=16, homogeneous=False)
            grid_left = Gtk.Grid(column_spacing=10, row_spacing=10)
            grid_right = Gtk.Grid(column_spacing=10, row_spacing=10)
            grid.pack_start(grid_left, True, True, 0)
            grid.pack_start(grid_right, True, True, 0)

            def _add_row(row, label_a, widget_a, label_b, widget_b):
                la = Gtk.Label(label=label_a, xalign=0)
                lb = Gtk.Label(label=label_b, xalign=0)
                for widget, label in ((widget_a, la), (widget_b, lb)):
                    if getattr(widget, "demiarch_row_id", None):
                        label.demiarch_row_id = widget.demiarch_row_id
                widget_a.set_hexpand(True)
                widget_b.set_hexpand(True)
                grid_left.attach(la, 0, row, 1, 1)
                grid_left.attach(widget_a, 1, row, 1, 1)
                grid_right.attach(lb, 0, row, 1, 1)
                grid_right.attach(widget_b, 1, row, 1, 1)
                return (la, widget_a, lb, widget_b)

            self.res_combo = Gtk.ComboBoxText()
            self.res_combo.connect("changed", self.on_res_changed)
            self.rate_combo = Gtk.ComboBoxText()
            self.rate_combo.connect("changed", self.on_rate_changed)
            _add_row(0, "Resolution", self.res_combo, "Refresh rate", self.rate_combo)

            self.scale_combo = Gtk.ComboBoxText()
            for s in SCALE_STEPS:
                self.scale_combo.append(fmt_scale(s), f"{fmt_scale(s)}×")
            self.scale_combo.append("auto", "Auto")
            self.scale_combo.connect("changed", self.on_scale_changed)

            self.transform_combo = Gtk.ComboBoxText()
            for code, label in TRANSFORMS:
                self.transform_combo.append(str(code), label)
            self.transform_combo.connect("changed", self.on_transform_changed)
            _add_row(1, "Scale", self.scale_combo, "Rotation", self.transform_combo)

            self.mirror_combo = Gtk.ComboBoxText()
            self.mirror_combo.connect("changed", self.on_mirror_changed)
            pos_box = Gtk.Box(spacing=6)
            pos_box.demiarch_row_id = "displays-position"  # Settings window Advanced (#661)
            self.pos_x = Gtk.SpinButton.new_with_range(-16384, 16384, 10)
            self.pos_x.set_width_chars(5)
            self.pos_y = Gtk.SpinButton.new_with_range(-16384, 16384, 10)
            self.pos_y.set_width_chars(5)
            self.pos_x.connect("value-changed", self.on_pos_spin_changed)
            self.pos_y.connect("value-changed", self.on_pos_spin_changed)
            pos_box.pack_start(Gtk.Label(label="X"), False, False, 0)
            pos_box.pack_start(self.pos_x, True, True, 0)
            pos_box.pack_start(Gtk.Label(label="Y"), False, False, 0)
            pos_box.pack_start(self.pos_y, True, True, 0)
            _add_row(2, "Mode", self.mirror_combo, "Position", pos_box)

            self.vrr_combo = Gtk.ComboBoxText()
            for code, label in VRR_MODES:
                self.vrr_combo.append(str(code), label)
            self.vrr_combo.connect("changed", self.on_vrr_changed)

            self.bitdepth_combo = Gtk.ComboBoxText()
            self.bitdepth_combo.demiarch_row_id = "displays-bitdepth"  # Settings window Advanced (#661)
            self.bitdepth_combo.append("8", "8-bit")
            self.bitdepth_combo.append("10", "10-bit")
            self.bitdepth_combo.connect("changed", self.on_bitdepth_changed)
            _add_row(3, "Adaptive sync (VRR)", self.vrr_combo, "Bit depth", self.bitdepth_combo)

            self.cm_combo = Gtk.ComboBoxText()
            for key, label in CM_PRESETS:
                self.cm_combo.append(key, label)
            self.cm_combo.connect("changed", self.on_cm_changed)
            self.hdr_hint = Gtk.Label(label="", xalign=0)
            self.hdr_hint.get_style_context().add_class("displays-muted")
            _add_row(4, "Color / HDR", self.cm_combo, "HDR support", self.hdr_hint)

            self.sdr_brightness_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.5, 3.0, 0.05)
            self.sdr_saturation_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 2.0, 0.05)
            for key, scale in (("sdrbrightness", self.sdr_brightness_scale),
                               ("sdrsaturation", self.sdr_saturation_scale)):
                scale.set_digits(2)
                scale.set_value_pos(Gtk.PositionType.RIGHT)
                scale.set_size_request(100, -1)
                scale.set_value(SDR_DEFAULTS[key])
                scale.connect("value-changed", self.on_sdr_changed, key)
            self.sdr_brightness_scale.set_tooltip_text("Brightness of normal (SDR) content while HDR is on")
            self.sdr_saturation_scale.set_tooltip_text("Saturation of normal (SDR) content while HDR is on")
            # Keep both sliders directly below Color / HDR. The right-hand grid is
            # shorter when Settings moves Position and Bit depth into Advanced.
            brightness_label = Gtk.Label(label="SDR brightness", xalign=0)
            saturation_label = Gtk.Label(label="SDR saturation", xalign=0)
            self.sdr_brightness_scale.set_hexpand(True)
            self.sdr_saturation_scale.set_hexpand(True)
            grid_left.attach(brightness_label, 0, 5, 1, 1)
            grid_left.attach(self.sdr_brightness_scale, 1, 5, 1, 1)
            grid_left.attach(saturation_label, 0, 6, 1, 1)
            grid_left.attach(self.sdr_saturation_scale, 1, 6, 1, 1)
            self.sdr_widgets = (
                brightness_label, self.sdr_brightness_scale,
                saturation_label, self.sdr_saturation_scale,
            )
            self.sync_sdr_controls(self.draft.get(self.selected_name))

            insp_card.pack_start(grid, False, False, 0)
            details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            if self.embedded:
                details.pack_start(canvas_card, False, False, 0)
            details.pack_start(insp_card, True, True, 0)
            self.auto_hdr = None
            self.auto_hdr_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            dg.style(self.auto_hdr_card, "demiarch-card")
            details.pack_start(self.auto_hdr_card, False, False, 0)
            hdr_title = dg.style(Gtk.Label(label="All displays", xalign=0), "displays-section-title")
            self.auto_hdr_card.pack_start(hdr_title, False, False, 0)

            self.auto_hdr_status = dg.style(Gtk.Label(label="", xalign=0), "displays-muted")
            self.auto_hdr_status.set_line_wrap(True)
            self.auto_hdr_status.set_no_show_all(True)

            def auto_hdr_status(message, error=False):
                self.auto_hdr_status.set_text(("Error: " if error else "") + message)
                self.auto_hdr_status.show()

            try:
                here = os.path.dirname(os.path.realpath(__file__))
                ui = sys.modules.get("common_settings_ui")
                if ui is None:
                    loader = importlib.machinery.SourceFileLoader(
                        "common_settings_ui", os.path.join(here, "common-settings.py")
                    )
                    spec = importlib.util.spec_from_loader(loader.name, loader)
                    ui = importlib.util.module_from_spec(spec)
                    loader.exec_module(ui)
                    sys.modules["common_settings_ui"] = ui
                section = ui.CommonSettingsSection(
                    ui.load_store(here), dg, Gtk, ui.DISPLAYS_SETTINGS, auto_hdr_status
                )
                section.build(self.auto_hdr_card)
                self.auto_hdr = section
                hdr_hint = dg.style(
                    Gtk.Label(
                        label="Automatic HDR applies immediately to all displays. "
                        "A display set to HDR under Color / HDR stays in HDR.",
                        xalign=0,
                    ),
                    "displays-muted",
                )
                hdr_hint.set_line_wrap(True)
                self.auto_hdr_card.pack_start(hdr_hint, False, False, 0)
            except (ImportError, OSError, ValueError, KeyError) as err:
                auto_hdr_status(f"Automatic HDR setting is unavailable: {err}", True)
            self.auto_hdr_card.pack_start(self.auto_hdr_status, False, False, 0)
            scroll.add(details)
            self.win.content.pack_start(scroll, True, True, 0)

            # Footer action bar
            footer = Gtk.Box(spacing=10)
            self.status_label = Gtk.Label(label="", xalign=0)
            self.status_label.get_style_context().add_class("displays-muted")
            self.discard_btn = Gtk.Button(label="Discard")
            self.discard_btn.connect("clicked", lambda *_: self.reload_live())
            self.apply_btn = Gtk.Button(label="Apply")
            self.apply_btn.get_style_context().add_class("suggested-action")
            self.apply_btn.connect("clicked", self.on_apply)
            footer.pack_start(self.status_label, True, True, 0)
            footer.pack_end(self.apply_btn, False, False, 0)
            footer.pack_end(self.discard_btn, False, False, 0)
            self.win.content.pack_end(footer, False, False, 0)

            if self.embedded:
                # A page has no delete-event; it is destroyed with the combined window.
                self.win.connect("destroy", self.on_page_destroy)
                host.window.connect("key-press-event", self.on_window_key)
            else:
                self.win.connect("delete-event", self.on_close)
                self.win.connect("key-press-event", self.on_window_key)

            self.reload_live()
            self.win.show_all()

        def reload_live(self):
            self.live_monitors = load_monitors()
            saved = read_display_lua()
            self.draft = {m["name"]: copy.deepcopy(m) for m in self.live_monitors}
            self.draft_primary = effective_primary(self.live_monitors, saved)
            if self.selected_name not in self.draft:
                self.selected_name = self.draft_primary or (self.live_monitors[0]["name"] if self.live_monitors else None)
            matched = match_profile(self.live_monitors)
            sub = f"{len(self.live_monitors)} monitor(s)"
            if matched:
                sub += f" • Profile: {matched['name']}"
            self.win.header.set_subtitle(sub)
            self.rebuild_selector_strip()
            self.populate_inspector()
            self.update_dirty_state()
            if self.auto_hdr is not None:
                self.auto_hdr.refresh()
                self.auto_hdr_card.set_sensitive(self._tx is None)
            self.canvas.queue_draw()

        def rebuild_selector_strip(self):
            for child in self.selector_strip.get_children():
                self.selector_strip.remove(child)
            for name in sorted(self.draft.keys()):
                cfg = self.draft[name]
                label = name
                if name == self.draft_primary:
                    label += " ★"
                if cfg.get("disabled"):
                    label += " (off)"
                elif cfg.get("mirror"):
                    label += f" (mirror {cfg['mirror']})"
                btn = Gtk.Button(label=label)
                ctx = btn.get_style_context()
                ctx.add_class("displays-pill")
                if cfg.get("disabled"):
                    ctx.add_class("disabled-mon")
                if name == self.selected_name:
                    ctx.add_class("suggested-action")
                btn.connect("clicked", lambda _b, n=name: self.select_monitor(n))
                self.selector_strip.pack_start(btn, False, False, 0)
            self.selector_strip.show_all()

        def select_monitor(self, name):
            if name not in self.draft:
                return
            self.selected_name = name
            self.rebuild_selector_strip()
            self.populate_inspector()
            self.canvas.queue_draw()

        def populate_inspector(self):
            self._updating_ui = True
            try:
                cfg = self.draft.get(self.selected_name)
                if not cfg:
                    self.mon_title.set_text("No monitor selected")
                    self.mon_subtitle.set_text("")
                    self.sync_sdr_controls(None)
                    return
                self.mon_title.set_text(cfg["name"])
                self.mon_subtitle.set_text(cfg.get("description") or cfg.get("model") or "")
                enabled = not cfg.get("disabled", False)
                self.enable_switch.set_active(enabled)
                is_prim = (cfg["name"] == self.draft_primary)
                self.primary_btn.set_label("Primary ★" if is_prim else "Set as primary")
                self.primary_btn.set_sensitive(enabled and not is_prim)

                # Resolution & rate
                self.res_combo.remove_all()
                resolutions = available_resolutions(cfg)
                cur = parse_mode_string(cfg["mode"])
                cur_res = f"{cur[0]}x{cur[1]}" if cur else (resolutions[0] if resolutions else "")
                if cur_res and cur_res not in resolutions:
                    resolutions.insert(0, cur_res)
                for r in resolutions:
                    self.res_combo.append(r, r)
                if cur_res:
                    self.res_combo.set_active_id(cur_res)

                self._populate_rates(cfg, cur_res, fmt_rate(cur[2]) if cur else None)

                # Scale
                sc = fmt_scale(cfg["scale"])
                if not self.scale_combo.set_active_id(sc):
                    self.scale_combo.append(sc, f"{sc}×")
                    self.scale_combo.set_active_id(sc)

                self.transform_combo.set_active_id(str(int(cfg.get("transform", 0))))

                # Extended vs Mirrored
                self.mirror_combo.remove_all()
                self.mirror_combo.append("none", "Extended")
                for other in sorted(self.draft.keys()):
                    if other != cfg["name"]:
                        self.mirror_combo.append(other, f"Mirror {other}")
                self.mirror_combo.set_active_id(cfg.get("mirror") or "none")

                self.pos_x.set_value(int(cfg.get("x", 0)))
                self.pos_y.set_value(int(cfg.get("y", 0)))
                self.pos_x.set_sensitive(enabled and not cfg.get("mirror"))
                self.pos_y.set_sensitive(enabled and not cfg.get("mirror"))

                self.vrr_combo.set_active_id(str(int(cfg.get("vrr", 0))))
                self.bitdepth_combo.set_active_id(str(int(cfg.get("bitdepth", 8))))
                self.cm_combo.set_active_id(str(cfg.get("cm", "auto")))
                self.sync_sdr_controls(cfg)
                self.hdr_hint.set_text("Supported" if cfg.get("supports_hdr") else "Not advertised by output")

                for w in (self.res_combo, self.rate_combo, self.scale_combo, self.transform_combo,
                          self.mirror_combo, self.vrr_combo, self.bitdepth_combo, self.cm_combo):
                    w.set_sensitive(enabled)
            finally:
                self._updating_ui = False

        def _populate_rates(self, cfg, res_str, preferred_rate=None):
            self.rate_combo.remove_all()
            rates = available_rates(cfg, res_str) if res_str else []
            if preferred_rate and preferred_rate not in rates:
                rates.insert(0, preferred_rate)
            for rt in rates:
                self.rate_combo.append(rt, f"{rt} Hz")
            if preferred_rate and preferred_rate in rates:
                self.rate_combo.set_active_id(preferred_rate)
            elif rates:
                self.rate_combo.set_active(0)

        def sync_position_spins(self):
            cfg = self.draft.get(self.selected_name)
            if not cfg:
                return
            self._updating_ui = True
            try:
                self.pos_x.set_value(int(cfg.get("x", 0)))
                self.pos_y.set_value(int(cfg.get("y", 0)))
            finally:
                self._updating_ui = False

        def _current_cfg(self):
            if self._updating_ui or not self.selected_name:
                return None
            return self.draft.get(self.selected_name)

        def on_snap_toggled(self, btn):
            self.canvas.snap_enabled = btn.get_active()

        def on_normalize(self, _btn):
            normalize_positions(self.draft)
            self.sync_position_spins()
            self.update_dirty_state()
            self.canvas.queue_draw()

        def on_enable_toggled(self, sw, _pspec):
            cfg = self._current_cfg()
            if cfg is None:
                return
            want_disabled = not sw.get_active()
            if want_disabled == bool(cfg.get("disabled")):
                # Switch already matches the draft (e.g. restored after a refusal); nothing to do.
                return
            if want_disabled and not cfg.get("disabled"):
                trial = copy.deepcopy(self.draft)
                trial[cfg["name"]]["disabled"] = True
                if not has_active_output(trial):
                    self._updating_ui = True
                    try:
                        sw.set_active(True)
                    finally:
                        self._updating_ui = False
                    self.status_label.set_text(
                        f"Cannot disable {cfg['name']}: at least one display must stay enabled and extended"
                    )
                    return
            cfg["disabled"] = want_disabled
            self.populate_inspector()
            self.rebuild_selector_strip()
            self.update_dirty_state()
            self.canvas.queue_draw()

        def on_set_primary(self, _btn):
            if not self.selected_name:
                return
            self.draft_primary = self.selected_name
            self.populate_inspector()
            self.rebuild_selector_strip()
            self.update_dirty_state()
            self.canvas.queue_draw()

        def on_res_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            res_str = self.res_combo.get_active_id()
            if not res_str:
                return
            self._updating_ui = True
            try:
                self._populate_rates(cfg, res_str)
            finally:
                self._updating_ui = False
            rate = self.rate_combo.get_active_id() or "60.00"
            cfg["mode"] = f"{res_str}@{rate}"
            self.update_dirty_state()
            self.canvas.queue_draw()

        def on_rate_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            res_str = self.res_combo.get_active_id()
            rate = self.rate_combo.get_active_id()
            if res_str and rate:
                cfg["mode"] = f"{res_str}@{rate}"
                self.update_dirty_state()
                self.canvas.queue_draw()

        def on_scale_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            sc = self.scale_combo.get_active_id()
            if sc:
                cfg["scale"] = "auto" if sc == "auto" else float(sc)
                self.update_dirty_state()
                self.canvas.queue_draw()

        def on_transform_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            t = self.transform_combo.get_active_id()
            if t is not None:
                cfg["transform"] = int(t)
                self.update_dirty_state()
                self.canvas.queue_draw()

        def on_mirror_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            mid = self.mirror_combo.get_active_id()
            new_mirror = None if (not mid or mid == "none") else mid
            if new_mirror and new_mirror != cfg.get("mirror"):
                trial = copy.deepcopy(self.draft)
                trial[cfg["name"]]["mirror"] = new_mirror
                if not has_active_output(trial):
                    self.populate_inspector()
                    self.status_label.set_text(
                        f"Cannot mirror {cfg['name']}: at least one display must stay enabled and extended"
                    )
                    return
            cfg["mirror"] = new_mirror
            self.populate_inspector()
            self.rebuild_selector_strip()
            self.update_dirty_state()
            self.canvas.queue_draw()

        def on_pos_spin_changed(self, _spin):
            cfg = self._current_cfg()
            if cfg is None:
                return
            cfg["x"] = int(self.pos_x.get_value())
            cfg["y"] = int(self.pos_y.get_value())
            self.update_dirty_state()
            self.canvas.queue_draw()

        def on_vrr_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            v = self.vrr_combo.get_active_id()
            if v is not None:
                cfg["vrr"] = int(v)
                self.update_dirty_state()

        def on_bitdepth_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            b = self.bitdepth_combo.get_active_id()
            if b is not None:
                cfg["bitdepth"] = int(b)
                self.update_dirty_state()

        def sync_sdr_controls(self, cfg):
            visible = bool(cfg) and is_hdr(cfg)
            previous = self._updating_ui
            self._updating_ui = True
            try:
                if cfg:
                    for key, scale in (("sdrbrightness", self.sdr_brightness_scale),
                                       ("sdrsaturation", self.sdr_saturation_scale)):
                        value = cfg.get(key)
                        scale.set_value(SDR_DEFAULTS[key] if value is None else value)
                        scale.set_sensitive(not cfg.get("disabled", False))
                for widget in self.sdr_widgets:
                    widget.set_no_show_all(False)
                    if visible:
                        widget.show_all()
                    else:
                        widget.hide()
                    widget.set_no_show_all(True)
            finally:
                self._updating_ui = previous

        def on_sdr_changed(self, scale, key):
            cfg = self._current_cfg()
            if cfg is not None and is_hdr(cfg):
                cfg[key] = round(float(scale.get_value()), 2)
                self.update_dirty_state()

        def on_cm_changed(self, _combo):
            cfg = self._current_cfg()
            if cfg is None:
                return
            cm = self.cm_combo.get_active_id()
            if cm:
                cfg["cm"] = cm
                if cm in ("hdr", "hdredid") and cfg.get("bitdepth", 8) < 10:
                    cfg["bitdepth"] = 10
                    self._updating_ui = True
                    self.bitdepth_combo.set_active_id("10")
                    self._updating_ui = False
                self.sync_sdr_controls(cfg)
                self.update_dirty_state()

        def is_dirty(self):
            live_map = {m["name"]: strip_runtime_fields(m) for m in self.live_monitors}
            draft_map = {n: strip_runtime_fields(c) for n, c in self.draft.items()}
            saved = read_display_lua()
            live_primary = effective_primary(self.live_monitors, saved)
            legacy_hdr = any(
                "_sdr_previous" in c and is_hdr(c) and not c.get("disabled")
                for c in self.draft.values()
            )
            return live_map != draft_map or self.draft_primary != live_primary or legacy_hdr

        def update_dirty_state(self):
            dirty = self.is_dirty()
            self.apply_btn.set_sensitive(dirty and self._tx is None)
            self.discard_btn.set_sensitive(dirty and self._tx is None)
            if dirty:
                self.status_label.set_text("Unsaved changes — click Apply to preview with revert timer")
            else:
                self.status_label.set_text(f"Last action: {read_last_action()}")

        def on_identify(self, _btn):
            plan = build_identify_plan(list(self.draft.values()), seconds=3)
            show_identify_overlays(plan, standalone=False)

        def on_apply(self, _btn):
            if self._tx is not None:
                # A preview is already waiting for confirmation: bring its popup back
                # instead of starting a second transaction, popup, or timer.
                self.show_confirm_popup()
                return
            if leaves_no_active_output(self.live_monitors, self.draft):
                self.status_label.set_text(
                    "Cannot apply: at least one display must stay enabled and extended"
                )
                return
            tx = SafeApplyTransaction(
                self.live_monitors,
                self.draft,
                new_primary=self.draft_primary,
                action_summary="gui apply",
            )
            try:
                tx.apply()
            except RuntimeError as err:
                self.status_label.set_text(f"Apply failed: {err}")
                return
            self._tx = tx
            # Changing automatic HDR reloads Hyprland, which would disturb the preview.
            self.auto_hdr_card.set_sensitive(False)
            self._countdown_left = confirm_seconds()
            self.apply_btn.set_sensitive(False)
            self.discard_btn.set_sensitive(False)
            self.show_confirm_popup()
            self._start_countdown()

        def _tick_countdown(self):
            if self._tx is None:
                self._countdown_id = None
                return False
            self._countdown_left -= 1
            if self._countdown_left <= 0:
                self.finish_safe_apply(keep=False)
                return False
            self._refresh_confirm_popup()
            return True

        # ── Keep/revert confirmation popup (#426) ──
        def _countdown_text(self):
            return f"Keep these display settings? Reverting in {self._countdown_left}s…"

        def _start_countdown(self):
            """Run exactly one countdown timer for the pending preview."""
            self._stop_countdown()
            self._countdown_id = GLib.timeout_add_seconds(1, self._tick_countdown)

        def _stop_countdown(self):
            if self._countdown_id:
                GLib.source_remove(self._countdown_id)
                self._countdown_id = None

        def show_confirm_popup(self):
            """Show the confirmation as its own modal popup; reuse it if it is already open."""
            if self._confirm_popup is not None:
                self._refresh_confirm_popup()
                self._confirm_popup.present()
                # Revert holds focus, so Space/Enter on a broken or black screen reverts.
                self.revert_now_btn.grab_focus()
                return self._confirm_popup
            # Embedded, the dialog belongs to the outer Settings window (host.window).
            parent = getattr(self.win, "window", self.win)
            if parent is self.win:
                dlg = Gtk.Dialog(
                    title="Keep these display settings?",
                    transient_for=self.win,
                    modal=True,
                )
            else:
                # Embedded in Settings: keep non-modal so closing Settings reverts and closes immediately.
                dlg = Gtk.Dialog(title="Keep these display settings?", modal=False)
                dlg.set_transient_for(parent)
            dlg.set_destroy_with_parent(True)
            dg.style(dlg, "demiarch-settings")
            dlg.set_resizable(False)
            dlg.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
            header = Gtk.HeaderBar(title="Keep these display settings?", show_close_button=True)
            dlg.set_titlebar(header)

            area = dlg.get_content_area()
            area.set_spacing(10)
            area.set_border_width(16)
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.get_style_context().add_class("displays-countdown")
            self.countdown_label = Gtk.Label(label=self._countdown_text(), xalign=0)
            self.countdown_label.get_style_context().add_class("countdown-text")
            self.countdown_label.set_line_wrap(True)
            hint = Gtk.Label(
                label="Keep changes to save these settings, or Revert to go back.", xalign=0
            )
            hint.get_style_context().add_class("displays-muted")
            hint.set_line_wrap(True)
            card.pack_start(self.countdown_label, False, False, 0)
            card.pack_start(hint, False, False, 0)
            area.pack_start(card, True, True, 0)

            self.revert_now_btn = Gtk.Button(label="Revert")
            self.revert_now_btn.connect("clicked", lambda *_: self.finish_safe_apply(keep=False))
            self.keep_btn = Gtk.Button(label="Keep changes")
            self.keep_btn.get_style_context().add_class("suggested-action")
            self.keep_btn.connect("clicked", lambda *_: self.finish_safe_apply(keep=True))
            actions = dlg.get_action_area()
            actions.pack_end(self.keep_btn, False, False, 0)
            actions.pack_end(self.revert_now_btn, False, False, 0)

            dlg.connect("delete-event", self._on_confirm_popup_delete)
            dlg.connect("key-press-event", self._on_confirm_popup_key)
            dlg.connect("destroy", self._on_confirm_popup_destroy)
            self._confirm_popup = dlg
            dlg.show_all()
            # Focus Revert, not Keep changes: a blind Space/Enter must never save a broken mode.
            self.revert_now_btn.grab_focus()
            return dlg

        def _refresh_confirm_popup(self):
            if self._confirm_popup is not None:
                self.countdown_label.set_text(self._countdown_text())

        def _destroy_confirm_popup(self):
            dlg = self._confirm_popup
            self._confirm_popup = None
            if dlg is not None:
                dlg.destroy()

        def _on_confirm_popup_delete(self, *_args):
            # Close button: treat like Revert so an unconfirmed preview never stays applied.
            if self._tx is not None:
                self.finish_safe_apply(keep=False)
            else:
                self._destroy_confirm_popup()
            return True

        def _on_confirm_popup_key(self, _widget, event):
            if event.keyval == Gdk.KEY_Escape:
                if self._tx is not None:
                    self.finish_safe_apply(keep=False)
                else:
                    self._destroy_confirm_popup()
                return True
            return False

        def _on_confirm_popup_destroy(self, dlg):
            if self._confirm_popup is not dlg:
                return
            # Destroyed from outside (e.g. with its parent): revert the pending preview.
            self._confirm_popup = None
            if self._tx is not None:
                self.finish_safe_apply(keep=False)

        def finish_safe_apply(self, keep):
            self._stop_countdown()
            tx = self._tx
            self._tx = None
            self._destroy_confirm_popup()
            if tx is not None:
                if keep:
                    tx.commit()
                else:
                    tx.revert()
            self.reload_live()

        def on_reset_all(self, _btn):
            if self._tx is not None:
                return
            path = display_lua_path()
            if os.path.exists(path):
                os.unlink(path)
            try:
                run_hyprctl(["reload"])
            except (OSError, subprocess.SubprocessError):
                pass
            sync_xdpi()
            record_last_action("gui reset all")
            self.reload_live()

        def rebuild_profiles_popover(self):
            for child in self.profiles_box.get_children():
                self.profiles_box.remove(child)
            data = load_profiles()
            matched = match_profile(self.live_monitors, data)
            matched_id = matched["id"] if matched else None

            save_row = Gtk.Box(spacing=6)
            entry = Gtk.Entry()
            entry.set_placeholder_text("Profile name")
            save_btn = Gtk.Button(label="Save")
            save_btn.get_style_context().add_class("suggested-action")

            def _do_save(_b):
                upsert_profile(entry.get_text(), list(self.draft.values()), primary=self.draft_primary)
                self.profiles_popover.popdown()
                self.reload_live()

            save_btn.connect("clicked", _do_save)
            save_row.pack_start(entry, True, True, 0)
            save_row.pack_end(save_btn, False, False, 0)
            self.profiles_box.pack_start(save_row, False, False, 0)

            if data.get("profiles"):
                self.profiles_box.pack_start(Gtk.Separator(), False, False, 2)
                for p in data["profiles"]:
                    row = Gtk.Box(spacing=6)
                    title = p["name"] + (" (current hardware)" if p["id"] == matched_id else "")
                    lbl = Gtk.Label(label=title, xalign=0)
                    apply_b = Gtk.Button(label="Apply")
                    apply_b.connect("clicked", lambda _b, pid=p["id"]: self._apply_saved_profile(pid))
                    del_b = Gtk.Button(label="Delete")
                    del_b.connect("clicked", lambda _b, pid=p["id"]: self._delete_saved_profile(pid))
                    row.pack_start(lbl, True, True, 0)
                    row.pack_end(del_b, False, False, 0)
                    row.pack_end(apply_b, False, False, 0)
                    self.profiles_box.pack_start(row, False, False, 0)
            else:
                empty = Gtk.Label(label="No saved profiles yet", xalign=0)
                empty.get_style_context().add_class("displays-muted")
                self.profiles_box.pack_start(empty, False, False, 0)
            self.profiles_box.show_all()

        def _apply_saved_profile(self, pid):
            prof = find_profile(pid)
            self.profiles_popover.popdown()
            if not prof:
                return
            trial = copy.deepcopy(self.draft)
            for name, cfg in (prof.get("monitors") or {}).items():
                if name in trial:
                    for key in SDR_DEFAULTS:
                        trial[name].pop(key, None)
                    trial[name].update(cfg)
            if not has_active_output(trial):
                self.status_label.set_text(
                    f"Cannot apply profile {prof.get('name', pid)}: it would leave no enabled, extended display"
                )
                return
            for name, cfg in (prof.get("monitors") or {}).items():
                if name in self.draft:
                    for key in SDR_DEFAULTS:
                        self.draft[name].pop(key, None)
                    self.draft[name].update(cfg)
            if prof.get("primary") in self.draft:
                self.draft_primary = prof["primary"]
            self.populate_inspector()
            self.rebuild_selector_strip()
            self.canvas.queue_draw()
            self.on_apply(None)

        def _delete_saved_profile(self, pid):
            remove_profile(pid)
            self.rebuild_profiles_popover()
            self.reload_live()

        def on_window_key(self, _widget, event):
            if event.keyval == Gdk.KEY_Escape and self._tx is not None:
                self.finish_safe_apply(keep=False)
                return True
            return False

        def on_close(self, *_args):
            if self._tx is not None:
                self.finish_safe_apply(keep=False)
            else:
                self._destroy_confirm_popup()
            Gtk.main_quit()
            return False

        def revert_pending_preview(self):
            """Revert an unconfirmed preview and stop its countdown."""
            if self._tx is not None:
                self.finish_safe_apply(keep=False)
            else:
                self._stop_countdown()
                self._destroy_confirm_popup()

        def on_page_destroy(self, *_args):
            self.revert_pending_preview()

    app_win = DisplaysWindow(host)
    if host is not None:
        return app_win

    def _on_quit_signal(_signum, _frame):
        # Revert an unconfirmed preview before exiting so a killed window never leaves it applied.
        if app_win._tx is not None:
            try:
                app_win.finish_safe_apply(keep=False)
            except Exception:
                pass
        Gtk.main_quit()

    # SIGTERM exits promptly even when the main thread is blocked; the unconfirmed-preview
    # revert still runs first when the main loop can run it (#561).
    if host is None:
        dg.install_shutdown_signals(
            on_shutdown=lambda: _on_quit_signal(None, None),
            grace_seconds=2.0,
            quit_loop=False,
        )
    Gtk.main()
    return 0


# ──────────────────────────────────────────────────────────────────── argument parser ──

def build_parser():
    p = argparse.ArgumentParser(
        prog="displays.py",
        description="Native multi-monitor Displays settings app and CLI for Hyprland.",
    )
    sub = p.add_subparsers(dest="command")

    sub.add_parser("gui", help="Open the Displays GTK window (default)")
    sub.add_parser("settings", help="Alias for gui")

    sp = sub.add_parser("status", help="Show current monitors, profile, config path, and last action")
    sp.add_argument("--json", action="store_true", help="Output structured JSON")

    sub.add_parser("last", help="Print the last recorded action")
    sub.add_parser("list", help="List enabled monitors (NAME<TAB>MODE<TAB>SCALE<TAB>DESC)")

    sp = sub.add_parser("resolutions", help="List supported resolutions for a monitor")
    sp.add_argument("name")

    sp = sub.add_parser("rates", help="List supported refresh rates for a monitor at WxH")
    sp.add_argument("name")
    sp.add_argument("resolution")

    sp = sub.add_parser("set", help="Change settings for one monitor")
    sp.add_argument("name")
    sp.add_argument("--mode", help="WIDTHxHEIGHT@RATE, preferred, or highrr")
    sp.add_argument("--resolution", help="WIDTHxHEIGHT")
    sp.add_argument("--rate", help="Refresh rate in Hz")
    sp.add_argument("--scale", help="Scale factor (e.g. 1, 1.25, 1.5, 2) or auto")
    sp.add_argument("--position", help="XxY or auto")
    sp.add_argument("--transform", type=int, help="Rotation/flip code 0..7")
    sp.add_argument("--vrr", help="Adaptive sync: 0/off, 1/on, 2/fullscreen")
    sp.add_argument("--bitdepth", type=int, help="Bit depth: 8 or 10")
    sp.add_argument("--cm", help="Color management preset: auto, srgb, wide, edid, hdr, hdredid")
    sp.add_argument("--hdr", choices=("on", "off"), help="Shorthand to enable/disable HDR (sets cm=hdr, bitdepth=10)")
    sp.add_argument("--sdr-brightness", type=cli_sdr("sdrbrightness"), metavar="VALUE",
                    help="Brightness of SDR content in HDR, 0.5 to 3.0 (default 1.2)")
    sp.add_argument("--sdr-saturation", type=cli_sdr("sdrsaturation"), metavar="VALUE",
                    help="Saturation of SDR content in HDR, 0.0 to 2.0 (default 1.0)")
    sp.add_argument("--sdr-eotf", type=cli_sdr("sdr_eotf"), metavar="CURVE",
                    help="SDR transfer curve in HDR: default, auto, srgb, gamma22, gamma22force (default: gamma22)")
    sp.add_argument("--mirror", help="Mirror source monitor name, or 'none' to extend")
    sp.add_argument("--enable", action="store_true", help="Enable monitor")
    sp.add_argument("--disable", action="store_true", help="Disable monitor")
    sp.add_argument("--primary", action="store_true", help="Mark as primary monitor")
    sp.add_argument("--dry-run", action="store_true", help="Print planned changes without applying")
    sp.add_argument("--no-confirm", action="store_true", default=True, help="Save immediately without countdown")
    sp.add_argument("--confirm", dest="no_confirm", action="store_false", help="Wait for keep/revert confirmation")

    sp = sub.add_parser("apply", help="Apply mode and scale to one monitor")
    sp.add_argument("name")
    sp.add_argument("mode")
    sp.add_argument("scale")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--no-confirm", action="store_true")

    sp = sub.add_parser("enable", help="Enable a monitor")
    sp.add_argument("name")
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("disable", help="Disable a monitor")
    sp.add_argument("name")
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("primary", help="Set the primary monitor")
    sp.add_argument("name")
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("mirror", help="Mirror NAME onto SOURCE")
    sp.add_argument("name")
    sp.add_argument("source")
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("extend", help="Switch NAME back to extended mode")
    sp.add_argument("name")
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("arrange", help="Set positions as NAME=XxY ...")
    sp.add_argument("specs", nargs="+")
    sp.add_argument("--normalize", action="store_true", help="Shift layout so min X and Y are 0")
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("reset", help="Remove saved display overrides for NAME or all monitors")
    sp.add_argument("name", nargs="?")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--no-confirm", action="store_true")

    sp = sub.add_parser("profiles", help="Manage saved per-hardware-set hotplug profiles")
    sp.add_argument("profile_cmd", nargs="?", default="list", choices=("list", "match", "save", "apply", "delete"))
    sp.add_argument("target", nargs="?", help="Profile name or id")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("identify", help="Show on-screen monitor identification badges")
    sp.add_argument("--seconds", type=int, default=3)
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("hotplug", help="Apply matching saved profile or watch Hyprland hotplug events")
    sp.add_argument("hotplug_cmd", nargs="?", default="apply", choices=("apply", "watch"))
    sp.add_argument("--dry-run", action="store_true")

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.command
    if cmd in (None, "gui", "settings"):
        return run_gui()
    if cmd == "status":
        return cmd_status(args)
    if cmd == "last":
        print(read_last_action())
        return 0
    if cmd == "list":
        return cmd_list(args)
    if cmd == "resolutions":
        return cmd_resolutions(args)
    if cmd == "rates":
        return cmd_rates(args)
    if cmd == "set":
        return cmd_set(args)
    if cmd == "apply":
        return cmd_apply(args)
    if cmd == "enable":
        return cmd_toggle(args, disable=False)
    if cmd == "disable":
        return cmd_toggle(args, disable=True)
    if cmd == "primary":
        return cmd_primary(args)
    if cmd == "mirror":
        return cmd_mirror(args)
    if cmd == "extend":
        return cmd_extend(args)
    if cmd == "arrange":
        return cmd_arrange(args)
    if cmd == "reset":
        return cmd_reset(args)
    if cmd == "profiles":
        return cmd_profiles(args)
    if cmd == "identify":
        return cmd_identify(args)
    if cmd == "hotplug":
        return cmd_hotplug(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
