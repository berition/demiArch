#!/usr/bin/env python3
"""Hyprland settings (#420): expose all Hyprland 0.57.2 settings as GUI elements.

Reads the complete Hyprland 0.57.2 option catalog from hyprland-settings-schema.json,
merges live effective values from `hyprctl descriptions` when running inside Hyprland,
persists user overrides in ~/.config/demiarch/hyprland-settings.json, and generates
~/.config/demiarch/hyprland-settings.lua (loaded by ~/.config/hypr/user-settings.lua)
so overrides apply cleanly on `hyprctl reload` and persist across updates.

  hyprland-settings.py                     open the GTK3 Hyprland settings window
  hyprland-settings.py list [--category C] list options
  hyprland-settings.py get [KEY]           show current value or saved overrides
  hyprland-settings.py set KEY VALUE [--dry-run]
  hyprland-settings.py reset [KEY | --category C] [--dry-run]
  hyprland-settings.py status [--json]     show override count and paths
  hyprland-settings.py reduced-effects [status|on|off|toggle] [--json]
                                           Reduced Effects / Low-Power preset (#531)
  hyprland-settings.py dump                dump full schema + current values as JSON
"""
import fcntl
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
SCHEMA_PATH = os.path.join(HERE, "hyprland-settings-schema.json")

KEY_RE = re.compile(r"^[a-z0-9_.:-]+$")
RGBA_RE = re.compile(r"^rgba\(\s*([0-9a-fA-F]{8})\s*\)$")
RGB_RE = re.compile(r"^rgb\(\s*([0-9a-fA-F]{6})\s*\)$")
HEX_RE = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
HEX0X_RE = re.compile(r"^0x([0-9a-fA-F]{8})$", re.IGNORECASE)
BARE_HEX_RE = re.compile(r"^[0-9a-fA-F]{1,8}$")
ANGLE_RE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*deg$", re.IGNORECASE)

FONT_WEIGHT_NAMES = (
    "thin",
    "ultralight",
    "light",
    "semilight",
    "book",
    "normal",
    "medium",
    "semibold",
    "bold",
    "ultrabold",
    "heavy",
    "ultraheavy",
)

CATEGORY_LABELS = {
    "general": "General",
    "decoration": "Decoration",
    "animations": "Animations",
    "input": "Input",
    "gestures": "Gestures",
    "group": "Group",
    "misc": "Misc",
    "layers": "Layers",
    "binds": "Binds",
    "xwayland": "XWayland",
    "opengl": "OpenGL",
    "render": "Render",
    "cursor": "Cursor",
    "ecosystem": "Ecosystem",
    "debug": "Debug",
    "layout": "Layout",
    "dwindle": "Dwindle",
    "master": "Master",
    "scrolling": "Scrolling",
    "experimental": "Experimental",
    "input-capture": "Input Capture",
    "quirks": "Quirks",
}


def load_schema(path=SCHEMA_PATH):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    options = data["options"]
    by_key = {opt["key"]: opt for opt in options}
    categories = list(data["categories"])
    return data, options, by_key, categories


SCHEMA_DATA, OPTIONS, BY_KEY, CATEGORIES = load_schema()

# The schema catalog records Hyprland's own defaults; visuals.lua ships automatic HDR off (#602).
if "render:cm_auto_hdr" in BY_KEY:
    BY_KEY["render:cm_auto_hdr"]["default"] = 0
if "render:cm_sdr_eotf" in BY_KEY:
    BY_KEY["render:cm_sdr_eotf"]["default"] = "gamma22"

# input.lua turns Num Lock on by default (#589).
if "input:numlock_by_default" in BY_KEY:
    BY_KEY["input:numlock_by_default"]["default"] = True

# visuals.lua ships these wobble values (#748). The schema catalog still lists Hyprland's own.
SHIPPED_WOBBLE_DEFAULTS = {
    "decoration:wobble:enabled": True,
    "decoration:wobble:intensity": 1.0,
    "decoration:wobble:stiffness": 400,
    "decoration:wobble:damping": 24,
    "decoration:wobble:mass": 0.0001,
    "decoration:wobble:mesh": 5,
}
for _key, _default in SHIPPED_WOBBLE_DEFAULTS.items():
    if _key in BY_KEY:
        BY_KEY[_key]["default"] = _default

# demiarch-cursor plugin settings (#503). These are not part of the Hyprland 0.57.2 catalog,
# so they stay out of OPTIONS (and its 405 count) and are listed separately in the GUI.
# The plugin clamps morph_ms to 0-1000 (main.cpp), and 0 disables morphing.
CURSOR_MORPH_KEY = "plugin:demiarch_cursor:morph_ms"
PLUGIN_OPTIONS = [
    {
        "key": CURSOR_MORPH_KEY,
        "category": "cursor",
        "subsection": "demiarch-cursor",
        "label": "Cursor Morph Duration",
        "type": "int",
        "default": 330,
        "description": "How long the cursor takes to morph between shapes, in milliseconds (0 disables morphing).",
        "min": 0,
        "max": 1000,
        "plugin": True,
    },
    {
        "key": "plugin:demiarch_cursor:morph_style",
        "category": "cursor",
        "subsection": "demiarch-cursor",
        "label": "Cursor Morph Style",
        "type": "string",
        "default": "parametric",
        "choices": ["parametric", "blend"],
        "description": "How the cursor morphs between shapes: parametric keeps ring shapes in one piece, blend is the linear distance-field blend.",
        "plugin": True,
    },
    {
        "key": "plugin:demiarch_cursor:enabled",
        "category": "cursor",
        "subsection": "demiarch-cursor",
        "label": "Cursor Plugin Enabled",
        "type": "bool",
        "default": True,
        "description": "Draw the demiarch-cursor pointer. When off, the chosen cursor theme is shown.",
        "plugin": True,
    },
    {
        "key": "plugin:demiarch_cursor:size",
        "category": "cursor",
        "subsection": "demiarch-cursor",
        "label": "Cursor Plugin Size",
        "type": "int",
        "default": 0,
        "description": "Logical size of the demiarch-cursor pointer in pixels (0 follows the cursor size).",
        "min": 0,
        "max": 128,
        "plugin": True,
    },
    {
        "key": "plugin:demiarch_cursor:pack",
        "category": "cursor",
        "subsection": "demiarch-cursor",
        "label": "Cursor Pack",
        "type": "string",
        "default": "",
        "description": "Custom demiarch-cursor pack in ~/.config/demiarch/cursors (empty uses the built-in shapes).",
        "plugin": True,
    },
]
# Cursor theme choice (#516), saved by Settings -> Cursor. Not Hyprland config keys: they are
# written to the generated Lua as hl.env lines, which user-settings.lua runs after visuals.lua.
CURSOR_THEME_KEY = "demiarch:cursor:theme"
CURSOR_THEME_SIZE_KEY = "demiarch:cursor:theme_size"
CURSOR_ENV_OPTIONS = [
    {
        "key": CURSOR_THEME_KEY,
        "category": "cursor",
        "subsection": "theme",
        "label": "Cursor Theme",
        "type": "string",
        "default": "Adwaita",
        "description": "Cursor theme used when demiarch-cursor is off, and by GTK and Qt apps.",
        "env": ("XCURSOR_THEME", "HYPRCURSOR_THEME"),
    },
    {
        "key": CURSOR_THEME_SIZE_KEY,
        "category": "cursor",
        "subsection": "theme",
        "label": "Cursor Theme Size",
        "type": "int",
        "default": 24,
        "description": "Cursor theme size in pixels (HYPRCURSOR_SIZE and XCURSOR_SIZE).",
        "min": 8,
        "max": 256,
        "env": ("XCURSOR_SIZE", "HYPRCURSOR_SIZE"),
    },
]
for _opt in PLUGIN_OPTIONS + CURSOR_ENV_OPTIONS:
    BY_KEY[_opt["key"]] = _opt
GUI_OPTIONS = OPTIONS + PLUGIN_OPTIONS + CURSOR_ENV_OPTIONS

CURSOR_THEME_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+ -]{0,127}$")
CURSOR_PACK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def config_dir(environ=None):
    env = os.environ if environ is None else environ
    xdg = env.get("XDG_CONFIG_HOME")
    if xdg:
        base = xdg
    else:
        base = os.path.join(env.get("HOME", os.path.expanduser("~")), ".config")
    return os.path.join(base, "demiarch")


def json_overrides_path(environ=None):
    return os.path.join(config_dir(environ), "hyprland-settings.json")


def lua_overrides_path(environ=None):
    return os.path.join(config_dir(environ), "hyprland-settings.lua")


def _check_not_symlink(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"refusing to follow symlink: {path}")


def _ensure_safe_dir(path):
    # Check existing path components for symlinks on the target dir itself
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    _check_not_symlink(path)
    if not os.path.exists(path):
        os.mkdir(path, 0o700)
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"unsafe config directory: {path}")


def _atomic_write(path, content):
    directory = os.path.dirname(path)
    _ensure_safe_dir(directory)
    _check_not_symlink(path)
    fd, tmp_path = tempfile.mkstemp(prefix=".hyprland-settings.", dir=directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        _check_not_symlink(path)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _normalize_color_token(token, allow_hyprctl_hex=False):
    s = str(token).strip()
    m = RGBA_RE.match(s)
    if m:
        return f"rgba({m.group(1).lower()})"
    m = RGB_RE.match(s)
    if m:
        return f"rgba({m.group(1).lower()}ff)"
    m = HEX_RE.match(s)
    if m:
        h = m.group(1).lower()
        if len(h) == 6:
            return f"rgba({h}ff)"
        return f"rgba({h})"
    m = HEX0X_RE.match(s)
    if m:
        h = m.group(1).lower()
        # Hyprland 0xaarrggbb -> rgba(rrggbbaa)
        return f"rgba({h[2:8]}{h[0:2]})"
    if allow_hyprctl_hex:
        m = BARE_HEX_RE.match(s)
        if m:
            # Hyprland 0.57.2 descriptions formats Color ({:x}) and Gradient stops
            # (CHyprColor::getAsHex() {:x}) as bare AARRGGBB hex without leading zeros.
            h = s.lower().zfill(8)
            return f"rgba({h[2:8]}{h[0:2]})"
    raise ValueError(
        f"invalid color {token!r}; expected rgba(RRGGBBAA), rgb(RRGGBB), or #RRGGBB"
    )


def parse_color_rgba_floats(color_str):
    """Return (r, g, b, a) in 0.0..1.0 for a normalized color string, or None."""
    if not color_str:
        return None
    try:
        norm = _normalize_color_token(color_str)
    except ValueError:
        return None
    h = norm[5:13]
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
        int(h[6:8], 16) / 255.0,
    )


def rgba_floats_to_str(r, g, b, a=1.0):
    ri = max(0, min(255, int(round(r * 255))))
    gi = max(0, min(255, int(round(g * 255))))
    bi = max(0, min(255, int(round(b * 255))))
    ai = max(0, min(255, int(round(a * 255))))
    return f"rgba({ri:02x}{gi:02x}{bi:02x}{ai:02x})"


def _validate_str_choice(value, choices):
    for choice in choices:
        if not choice:
            continue
        if choice.endswith("*"):
            if value.startswith(choice[:-1]):
                return
        elif value == choice:
            return
    allowed = ", ".join(repr(c) for c in choices)
    raise ValueError(f"value {value!r} not allowed; expected one of {allowed}")


def validate_value(key, raw_value, allow_hyprctl_hex=False):
    """Validate and normalize a value for Hyprland option KEY."""
    if not isinstance(key, str) or not KEY_RE.match(key) or key not in BY_KEY:
        raise ValueError(f"unknown Hyprland option: {key!r}")
    opt = BY_KEY[key]
    kind = opt["type"]

    if kind == "bool":
        if isinstance(raw_value, bool):
            return raw_value
        if isinstance(raw_value, int) and raw_value in (0, 1):
            return bool(raw_value)
        if isinstance(raw_value, str):
            low = raw_value.strip().lower()
            if low in ("true", "1", "yes", "on"):
                return True
            if low in ("false", "0", "no", "off"):
                return False
        raise ValueError(f"{key}: expected boolean (true/false), got {raw_value!r}")

    if kind == "int":
        val = None
        if isinstance(raw_value, bool):
            raise ValueError(f"{key}: expected integer, got boolean")
        if isinstance(raw_value, int):
            val = raw_value
        elif isinstance(raw_value, str):
            s = raw_value.strip()
            if opt.get("map"):
                for name, num in opt["map"].items():
                    if s.lower() == name.lower():
                        val = num
                        break
            if val is None:
                try:
                    val = int(s, 10)
                except ValueError as exc:
                    raise ValueError(f"{key}: expected integer, got {raw_value!r}") from exc
        else:
            raise ValueError(f"{key}: expected integer, got {raw_value!r}")
        if "min" in opt and val < opt["min"]:
            raise ValueError(f"{key}: {val} is below minimum {opt['min']}")
        if "max" in opt and val > opt["max"]:
            raise ValueError(f"{key}: {val} exceeds maximum {opt['max']}")
        return val

    if kind == "float":
        if isinstance(raw_value, bool):
            raise ValueError(f"{key}: expected float, got boolean")
        try:
            val = float(raw_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key}: expected float, got {raw_value!r}") from exc
        if not math.isfinite(val):
            raise ValueError(f"{key}: float must be finite")
        if "min" in opt and val < opt["min"]:
            raise ValueError(f"{key}: {val} is below minimum {opt['min']}")
        if "max" in opt and val > opt["max"]:
            raise ValueError(f"{key}: {val} exceeds maximum {opt['max']}")
        return round(val, 6)

    if kind == "string":
        if not isinstance(raw_value, str):
            raise ValueError(f"{key}: expected string")
        if "\x00" in raw_value or chr(0) in raw_value:
            raise ValueError(f"{key}: NUL byte not allowed")
        if opt.get("choices"):
            _validate_str_choice(raw_value, opt["choices"])
        if key == CURSOR_THEME_KEY and not CURSOR_THEME_NAME_RE.match(raw_value):
            raise ValueError(f"{key}: invalid cursor theme name {raw_value!r}")
        if key == "plugin:demiarch_cursor:pack" and raw_value not in ("", "builtin") and not CURSOR_PACK_NAME_RE.match(raw_value):
            raise ValueError(f"{key}: invalid cursor pack name {raw_value!r}")
        return raw_value

    if kind == "color":
        if not isinstance(raw_value, str):
            raise ValueError(f"{key}: color must be a string (e.g. rgba(rrggbbaa))")
        s = raw_value.strip()
        if opt["default"] == "" and (s == "" or (allow_hyprctl_hex and s == "-1")):
            return ""
        return _normalize_color_token(s, allow_hyprctl_hex=allow_hyprctl_hex)

    if kind == "gradient":
        if isinstance(raw_value, dict):
            colors = raw_value.get("colors")
            if not isinstance(colors, list) or not colors:
                raise ValueError(f"{key}: gradient colors must be a non-empty list")
            norm_colors = [_normalize_color_token(c, allow_hyprctl_hex=allow_hyprctl_hex) for c in colors]
            angle = raw_value.get("angle", 0)
            try:
                angle_f = float(angle)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key}: invalid gradient angle {angle!r}") from exc
            if not math.isfinite(angle_f):
                raise ValueError(f"{key}: gradient angle must be finite")
            if len(norm_colors) == 1 and angle_f == 0:
                return norm_colors[0]
            return f"{' '.join(norm_colors)} {angle_f:g}deg"
        if not isinstance(raw_value, str):
            raise ValueError(f"{key}: gradient must be a color/gradient string")
        s = raw_value.strip()
        if opt["default"] == "" and (s == "" or (allow_hyprctl_hex and s == "-1")):
            return ""
        if allow_hyprctl_hex and opt["default"] == "" and s.lower() in ("ffffffff 0deg", "rgba(ffffffff) 0deg"):
            return ""
        tokens = s.split()
        if not tokens:
            raise ValueError(f"{key}: gradient cannot be empty")
        angle_f = None
        if len(tokens) > 1 and ANGLE_RE.match(tokens[-1]):
            angle_f = float(ANGLE_RE.match(tokens[-1]).group(1))
            if not math.isfinite(angle_f):
                raise ValueError(f"{key}: gradient angle must be finite")
            color_tokens = tokens[:-1]
        else:
            color_tokens = tokens
        if not color_tokens:
            raise ValueError(f"{key}: gradient needs at least one color")
        norm_colors = [_normalize_color_token(t, allow_hyprctl_hex=allow_hyprctl_hex) for t in color_tokens]
        if len(norm_colors) == 1 and (angle_f is None or angle_f == 0):
            return norm_colors[0]
        if angle_f is None:
            return " ".join(norm_colors)
        return f"{' '.join(norm_colors)} {angle_f:g}deg"

    if kind == "css_gap":
        if isinstance(raw_value, bool):
            raise ValueError(f"{key}: expected gap integer or 4-side gap")
        if isinstance(raw_value, int):
            return raw_value
        if isinstance(raw_value, dict):
            sides = {}
            for side in ("top", "right", "bottom", "left"):
                v = raw_value.get(side, 0)
                if isinstance(v, bool) or not isinstance(v, int):
                    raise ValueError(f"{key}: gap {side} must be an integer")
                sides[side] = v
            if len(set(sides.values())) == 1:
                return sides["top"]
            return f"{sides['top']} {sides['right']} {sides['bottom']} {sides['left']}"
        if isinstance(raw_value, str):
            parts = [p for p in re.split(r"[\s,]+", raw_value.strip()) if p]
            if len(parts) not in (1, 2, 3, 4):
                raise ValueError(f"{key}: expected 1 to 4 gap integers, got {raw_value!r}")
            try:
                nums = [int(p, 10) for p in parts]
            except ValueError as exc:
                raise ValueError(f"{key}: gap values must be integers") from exc
            if len(nums) == 1:
                return nums[0]
            if len(nums) == 2:
                nums = [nums[0], nums[1], nums[0], nums[1]]
            elif len(nums) == 3:
                nums = [nums[0], nums[1], nums[2], nums[1]]
            if len(set(nums)) == 1:
                return nums[0]
            return f"{nums[0]} {nums[1]} {nums[2]} {nums[3]}"
        raise ValueError(f"{key}: invalid css_gap {raw_value!r}")

    if kind == "vec2":
        if isinstance(raw_value, (list, tuple)) and len(raw_value) == 2:
            if any(isinstance(v, bool) for v in raw_value):
                raise ValueError(f"{key}: vec2 components must be numbers")
            try:
                x, y = float(raw_value[0]), float(raw_value[1])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key}: invalid vec2 {raw_value!r}") from exc
        elif isinstance(raw_value, str):
            parts = [p for p in re.split(r"[\s,]+", raw_value.strip()) if p]
            if len(parts) != 2:
                raise ValueError(f"{key}: vec2 requires two numbers (e.g. '4,3')")
            try:
                x, y = float(parts[0]), float(parts[1])
            except ValueError as exc:
                raise ValueError(f"{key}: invalid vec2 {raw_value!r}") from exc
        else:
            raise ValueError(f"{key}: invalid vec2 {raw_value!r}")
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError(f"{key}: vec2 numbers must be finite")
        vmin = opt.get("vec2_min")
        vmax = opt.get("vec2_max")
        if vmin and (x < vmin[0] or y < vmin[1]):
            raise ValueError(f"{key}: [{x:g}, {y:g}] is below minimum {vmin}")
        if vmax and (x > vmax[0] or y > vmax[1]):
            raise ValueError(f"{key}: [{x:g}, {y:g}] exceeds maximum {vmax}")
        return [round(x, 6), round(y, 6)]

    if kind == "font_weight":
        if isinstance(raw_value, bool):
            raise ValueError(f"{key}: invalid font_weight")
        if isinstance(raw_value, int):
            if raw_value < 0:
                raise ValueError(f"{key}: font weight must be >= 0")
            return raw_value
        if isinstance(raw_value, str):
            s = raw_value.strip().lower()
            if s in FONT_WEIGHT_NAMES:
                return s
            try:
                n = int(s, 10)
            except ValueError as exc:
                raise ValueError(
                    f"{key}: expected non-negative integer or weight name, got {raw_value!r}"
                ) from exc
            if n < 0:
                raise ValueError(f"{key}: font weight must be >= 0")
            return n
        raise ValueError(f"{key}: invalid font_weight {raw_value!r}")

    raise ValueError(f"unsupported option type: {kind}")


def lua_escape_string(s):
    return (
        '"'
        + s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        + '"'
    )

def format_lua_value(key, value):
    """Format a validated Python value as a Hyprland 0.57.2 Lua config literal."""
    opt = BY_KEY[key]
    kind = opt["type"]

    if kind == "bool":
        return "true" if value else "false"
    if kind == "int":
        return str(int(value))
    if kind == "float":
        s = f"{float(value):.6g}"
        return s
    if kind == "string":
        return lua_escape_string(str(value))
    if kind == "color":
        # Hyprland 0.57.2 LuaConfigColor requires a string, never a bare integer.
        return lua_escape_string(str(value))
    if kind == "gradient":
        tokens = str(value).split()
        angle_f = None
        if len(tokens) > 1 and ANGLE_RE.match(tokens[-1]):
            angle_f = float(ANGLE_RE.match(tokens[-1]).group(1))
            color_tokens = tokens[:-1]
        else:
            color_tokens = tokens
        if len(color_tokens) == 1 and (angle_f is None or angle_f == 0):
            return lua_escape_string(color_tokens[0])
        cols = ", ".join(lua_escape_string(c) for c in color_tokens)
        if angle_f is not None and angle_f != 0:
            return f"{{ colors = {{ {cols} }}, angle = {angle_f:g} }}"
        return f"{{ colors = {{ {cols} }} }}"
    if kind == "css_gap":
        if isinstance(value, int):
            return str(value)
        nums = [int(p) for p in str(value).split()]
        if len(nums) == 1:
            return str(nums[0])
        return f"{{ top = {nums[0]}, right = {nums[1]}, bottom = {nums[2]}, left = {nums[3]} }}"
    if kind == "vec2":
        return f"{{ {float(value[0]):g}, {float(value[1]):g} }}"
    if kind == "font_weight":
        if isinstance(value, int):
            return str(value)
        return lua_escape_string(str(value))
    raise ValueError(f"unsupported type {kind}")


def lua_config_segments(key):
    """Map Hyprland option key to nested hl.config table segments (ConfigManager.cpp:1114)."""
    normalized = key.replace(":", ".").replace("-", "_")
    return normalized.split(".")


def _load_tiling_layout():
    """Load tiling-layout.py (hyphenated name), which owns the layout option keys."""
    import importlib.machinery
    import importlib.util

    name = "demiarch_tiling_layout"
    if name in sys.modules:
        return sys.modules[name]
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HERE, "tiling-layout.py"))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def tiling_card_keys():
    """The 34 Hyprland keys edited by the tiling layout card (tiling-layout.py)."""
    return _load_tiling_layout().CARD_KEYS


TILING_CARD_MESSAGE = (
    "is set by the tiling layout card in Settings > Windows "
    "(or tiling-layout.py set KEY VALUE)"
)


def _card_text(tl, key, value):
    """A validated JSON override value as the text tiling-layout.py stores, or None."""
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, (list, tuple)):
        text = ",".join(f"{float(v):g}" for v in value)
    elif isinstance(value, float):
        text = f"{value:g}"
    else:
        text = str(value)
    try:
        return tl.normalize(key, text)
    except tl.Invalid:
        return None


def _migration_log_path(environ=None):
    env = os.environ if environ is None else environ
    state = env.get("XDG_STATE_HOME") or os.path.join(
        env.get("HOME", os.path.expanduser("~")), ".local", "state")
    return os.path.join(state, "demiarch", "tiling-layout-migration.log")


def _log_migration(lines, environ=None, echo=False):
    if not lines:
        return
    import datetime

    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    if echo:
        for line in lines:
            print(line)
    try:
        path = _migration_log_path(environ)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.islink(path):
            return
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(f"{stamp} {line}\n" for line in lines))
    except OSError:
        pass


def _read_json_raw(environ=None):
    """(status, data): status is missing, symlink, malformed, or ok."""
    path = json_overrides_path(environ)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "missing", None
    if stat.S_ISLNK(st.st_mode):
        return "symlink", None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError):
        return "malformed", None
    if not isinstance(raw, dict):
        return "malformed", None
    return "ok", raw


def _lua_has_card_keys(lua_text, keys):
    """True when generated Lua still sets a card-owned key (nested tables, one key per line)."""
    stack = []
    for line in lua_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("}"):
            if stack:
                stack.pop()
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*) = \{$", stripped)
        if m:
            stack.append(m.group(1))
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*) = ", stripped)
        if m and ":".join(stack + [m.group(1)]) in keys:
            return True
    return False


def migrate_tiling_layout_keys(environ=None, echo=False):
    """Move card-owned keys from hyprland-settings.json into tiling-layout.

    The card's values are applied by mode-common.lua before user-settings.lua loads the
    generated hyprland-settings.lua, so a card key saved in the JSON used to win silently.
    For each card key in the JSON, the JSON value (the one live before) is written into
    tiling-layout in the card's format, then removed from the JSON. The card file is written
    first, so an interruption leaves the JSON value in place and the next run finishes.
    Idempotent: once no card key is left in the JSON, only a stale generated Lua file that
    still sets a card key is written again. Never reloads Hyprland. Returns the moved keys.
    """
    tl = _load_tiling_layout()
    keys = tl.CARD_KEYS
    # tiling-layout.py resolves its file from the process environment.
    saved_env = None
    if environ is not None:
        saved_env = {k: os.environ.get(k) for k in ("HOME", "XDG_CONFIG_HOME")}
        for k in ("HOME", "XDG_CONFIG_HOME"):
            if k in environ:
                os.environ[k] = environ[k]
            else:
                os.environ.pop(k, None)
    try:
        return _migrate_tiling_layout_keys(tl, keys, environ, echo)
    finally:
        if saved_env is not None:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def _migrate_tiling_layout_keys(tl, keys, environ=None, echo=False):
    status, raw = _read_json_raw(environ)
    if status in ("symlink", "malformed"):
        return []
    present = [k for k in sorted(raw or {}) if k in keys]
    lua_path = lua_overrides_path(environ)
    if not present:
        try:
            if os.path.islink(lua_path) or not os.path.isfile(lua_path):
                return []
            with open(lua_path, "r", encoding="utf-8") as fh:
                lua_text = fh.read()
        except OSError:
            return []
        if _lua_has_card_keys(lua_text, keys):
            clean = load_overrides(environ, migrate=False)
            try:
                _atomic_write(lua_path, render_lua_overrides(clean))
            except (OSError, ValueError):
                pass
        return []

    lock_path = os.path.join(config_dir(environ), ".tiling-layout-migration.lock")
    try:
        _ensure_safe_dir(config_dir(environ))
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except (OSError, ValueError):
        return []
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        status, raw = _read_json_raw(environ)
        if status != "ok":
            return []
        present = [k for k in sorted(raw) if k in keys]
        if not present:
            return []
        card_path = tl.config_path()
        if os.path.islink(card_path) or os.path.islink(os.path.dirname(card_path)):
            return []
        saved = tl.read_saved()
        before_card = dict(saved)
        lines = []
        moved = []
        drop = set()
        for key in present:
            try:
                value = validate_value(key, raw[key])
            except ValueError:
                lines.append(f"tiling layout migration: kept {key} in hyprland-settings.json: "
                             f"invalid value {raw[key]!r}")
                continue
            text = _card_text(tl, key, value)
            if text is None:
                lines.append(f"tiling layout migration: kept {key} in hyprland-settings.json: "
                             f"value {raw[key]!r} is not valid for the tiling layout card")
                continue
            old = before_card.get(key)
            if text == tl.default_of(key):
                saved.pop(key, None)
            else:
                saved[key] = text
            drop.add(key)
            moved.append(key)
            lines.append(
                f"tiling layout migration: moved {key} from hyprland-settings.json to tiling-layout: "
                f"tiling-layout {old if old is not None else '(unset)'} -> {text} "
                f"(hyprland-settings.json value {json.dumps(raw[key])})"
            )
        kept = raw
        try:
            if saved != before_card:
                tl.write_saved(saved)
            if drop:
                kept = {k: v for k, v in raw.items() if k not in drop}
                _atomic_write(json_overrides_path(environ),
                              json.dumps(kept, indent=2, sort_keys=True) + "\n")
            clean = {}
            for key, val in kept.items():
                if key not in BY_KEY or key in keys:
                    continue
                try:
                    clean[key] = validate_value(key, val)
                except ValueError:
                    continue
            if drop:
                _atomic_write(lua_path, render_lua_overrides(clean))
        except (OSError, ValueError) as err:
            lines.append(f"tiling layout migration: could not finish: {err}")
            _log_migration(lines, environ, echo)
            return []
        _log_migration(lines, environ, echo)
        return moved
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def render_lua_overrides(overrides):
    """Render a dict of validated overrides as a Hyprland 0.57.2 Lua file."""
    header = (
        "-- Generated by demiArch Hyprland settings (#420). Do not edit by hand;\n"
        "-- edit via Settings -> Advanced or hyprland-settings.sh.\n"
    )
    # Skip empty unset color/gradient overrides that cannot be passed as "" to LuaConfigColor
    effective = {}
    plugin_effective = {}
    env_effective = {}
    card_keys = tiling_card_keys()
    for key in sorted(overrides):
        if key not in BY_KEY or key in card_keys:
            continue
        val = validate_value(key, overrides[key])
        if BY_KEY[key]["type"] in ("color", "gradient") and val == "":
            continue
        if BY_KEY[key].get("env"):
            env_effective[key] = val
        elif BY_KEY[key].get("plugin"):
            plugin_effective[key] = val
        else:
            effective[key] = val

    plugin_lua = render_plugin_overrides(plugin_effective) + render_env_overrides(env_effective)

    if not effective:
        return header + plugin_lua

    tree = {}
    for key, val in effective.items():
        node = tree
        segs = lua_config_segments(key)
        for seg in segs[:-1]:
            node = node.setdefault(seg, {})
        node[segs[-1]] = format_lua_value(key, val)

    def emit(node, indent=1):
        pad = "  " * indent
        lines = []
        for k in sorted(node):
            v = node[k]
            if isinstance(v, dict):
                lines.append(f"{pad}{k} = {{")
                lines.extend(emit(v, indent + 1))
                lines.append(f"{pad}}},")
            else:
                lines.append(f"{pad}{k} = {v},")
        return lines

    body = "\n".join(emit(tree, 1))
    return f"{header}\nhl.config({{\n{body}\n}})\n" + plugin_lua


def render_plugin_overrides(plugin_overrides):
    """Render plugin overrides, each guarded so an unloaded plugin is not an unknown key.

    plugins.lua only sets a plugin's keys when that plugin is loaded (hl.get_config is not
    nil); the same guard keeps a saved override from raising a config error on a computer
    where the plugin is missing or stale. user-settings.lua runs after plugins.lua, so a
    saved value wins over the shipped default.
    """
    if not plugin_overrides:
        return ""
    lines = []
    for key in sorted(plugin_overrides):
        segs = lua_config_segments(key)
        # plugin.<name>.<option>
        guard = ".".join(segs[:-1]) + ".enabled"
        # morph_style was added after the other demiarch-cursor keys, so an older
        # demiarch-cursor.so that is still loaded after an update has enabled but not
        # morph_style. Guard this override on the key itself.
        if key == "plugin:demiarch_cursor:morph_style":
            guard = ".".join(segs)
        value = format_lua_value(key, plugin_overrides[key])
        nested = value
        for seg in reversed(segs):
            nested = "{ " + seg + " = " + nested + " }"
        lines.append(f'if hl.get_config("{guard}") ~= nil then')
        lines.append(f"  hl.config({nested})")
        lines.append("end")
    return "\n".join(lines) + "\n"


def render_env_overrides(env_overrides):
    """Render cursor theme overrides as hl.env lines (#516)."""
    lines = []
    for key in sorted(env_overrides):
        value = env_overrides[key]
        text = lua_escape_string(str(value))
        for name in BY_KEY[key]["env"]:
            lines.append(f"hl.env({lua_escape_string(name)}, {text})")
    return "\n".join(lines) + "\n" if lines else ""


def load_overrides(environ=None, migrate=True):
    path = json_overrides_path(environ)
    _check_not_symlink(path)
    if migrate and os.path.isfile(path) and not os.path.islink(path):
        # Cheap check first: only migrate when the file names a card-owned key.
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            text = ""
        if any(('"' + k + '"') in text for k in tiling_card_keys()):
            migrate_tiling_layout_keys(environ)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    clean = {}
    for key, val in raw.items():
        if key not in BY_KEY:
            continue
        try:
            clean[key] = validate_value(key, val)
        except ValueError:
            continue
    return clean


CURSOR_PLUGIN_ENABLED_KEY = "plugin:demiarch_cursor:enabled"
GENERATED_CURSOR_THEME = "demiarch"
# Turning demiarch-cursor on or off changes which theme is the default (#517), so it
# re-applies the theme the same way a theme or theme size change does.
CURSOR_APPLY_KEYS = (CURSOR_THEME_KEY, CURSOR_THEME_SIZE_KEY, CURSOR_PLUGIN_ENABLED_KEY)


def sync_cursor_theme(before, after, environ=None):
    """Re-apply the cursor theme outside Hyprland when Advanced changed it.

    Hyprland reads demiarch:cursor:theme and demiarch:cursor:theme_size from the generated
    Lua, but GTK settings.ini, ~/.icons/default/index.theme, environment.d, gsettings and
    hyprctl setcursor are written by `cursor.sh apply`. Run it when one of those keys, or
    plugin:demiarch_cursor:enabled, was saved or reset here, so those stay in sync with
    Settings -> Cursor. Never raises.
    """
    if all(before.get(k) == after.get(k) for k in CURSOR_APPLY_KEYS):
        return False
    script = os.path.join(HERE, "cursor.sh")
    if not os.path.isfile(script):
        return False
    env = os.environ if environ is None else environ
    try:
        res = subprocess.run(
            ["bash", script, "apply"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=env,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def save_overrides(overrides, environ=None, dry_run=False):
    clean = {}
    for key in sorted(overrides):
        clean[key] = validate_value(key, overrides[key])
    lua_text = render_lua_overrides(clean)
    if dry_run:
        return clean, lua_text
    json_path = json_overrides_path(environ)
    lua_path = lua_overrides_path(environ)
    _atomic_write(json_path, json.dumps(clean, indent=2, sort_keys=True) + "\n")
    _atomic_write(lua_path, lua_text)
    return clean, lua_text


def in_hyprland(environ=None):
    env = os.environ if environ is None else environ
    return bool(env.get("HYPRLAND_INSTANCE_SIGNATURE")) and shutil.which("hyprctl", path=env.get("PATH")) is not None


def query_live_values(environ=None):
    """Return {key: live_value} from `hyprctl descriptions` when in Hyprland."""
    if not in_hyprland(environ):
        return {}
    env = os.environ if environ is None else environ
    try:
        res = subprocess.run(
            ["hyprctl", "descriptions"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            env=env,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        data = json.loads(res.stdout)
        if not isinstance(data, list):
            return {}
        live = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if name in BY_KEY and "current" in item:
                try:
                    live[name] = validate_value(name, item["current"], allow_hyprctl_hex=True)
                except ValueError:
                    pass
        return live
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def reload_hyprland(environ=None):
    """Reload Hyprland config so persisted overrides take effect immediately."""
    if not in_hyprland(environ):
        return False
    env = os.environ if environ is None else environ
    try:
        res = subprocess.run(
            ["hyprctl", "reload"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env=env,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def generated_cursor_theme_installed(environ=None):
    """True when the generated demiarch Xcursor theme (#517) is in a user icon folder."""
    env = os.environ if environ is None else environ
    home = env.get("HOME") or os.path.expanduser("~")
    data = env.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    for base in (os.path.join(data, "icons"), os.path.join(home, ".icons")):
        theme = os.path.join(base, GENERATED_CURSOR_THEME)
        if os.path.isdir(os.path.join(theme, "cursors")) and os.path.isfile(
            os.path.join(theme, "index.theme")
        ):
            return True
    return False



def _decimal_places(value, cap=6):
    try:
        number = abs(float(value))
    except (TypeError, ValueError):
        return 0
    text = f"{number:.{cap}f}".rstrip("0").rstrip(".")
    if "." not in text:
        return 0
    return len(text.split(".", 1)[1])


def float_step(opt):
    lo = opt.get("min", -100000.0)
    hi = opt.get("max", 100000.0)
    return 0.05 if (hi - lo) <= 5 else 0.1


def float_spin_digits(opt, value):
    """Digits for a float spin: enough for the step and the value, at most 6."""
    return min(6, max(2, _decimal_places(float_step(opt)), _decimal_places(value)))


def _as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def values_differ(key, value, default, option=None):
    """True when value differs from default, comparing numbers with a step-tied tolerance."""
    opt = BY_KEY.get(key, {}) if option is None else option
    kind = opt.get("type")
    if kind in ("int", "float"):
        left, right = _as_number(value), _as_number(default)
        if left is not None and right is not None:
            if kind == "int":
                return left != right
            step = float_step(opt)
            tolerance = min(step / 1000.0, 1e-6)
            # Keep a tiny value such as 0.0001 distinct from zero.
            scale = min(abs(left), abs(right))
            if scale > 0:
                tolerance = min(tolerance, scale / 1000.0)
            return abs(left - right) > tolerance
    if kind == "bool":
        return bool(value) != bool(default)
    if isinstance(value, str) and isinstance(default, str):
        return value.strip() != default.strip()
    return value != default


def setting_is_modified(key, overrides, live_values=None, option=None):
    """Modified means the saved value differs from the shipped default.

    A saved override that equals the shipped default is not modified. With no override,
    the shipped default applies, so a live value changed only by Reduced Effects is not
    treated as a user change.
    Dedicated panels pass their own option (type and shipped default) for settings kept
    outside hyprland-settings.json.
    """
    if key not in overrides:
        return False
    default = BY_KEY[key]["default"] if option is None else option["default"]
    return values_differ(key, overrides[key], default, option=option)


def effective_value(key, overrides, live_values=None, environ=None):
    if key in overrides:
        return overrides[key]
    if key == CURSOR_THEME_KEY:
        # #517: with no theme chosen, apps use the generated demiarch theme while
        # demiarch-cursor is on and that theme is installed. Show the same default here
        # that cursor-settings.py and user-settings.lua apply.
        enabled = overrides.get(CURSOR_PLUGIN_ENABLED_KEY, True)
        if enabled is not False and generated_cursor_theme_installed(environ):
            return GENERATED_CURSOR_THEME
    if live_values and key in live_values:
        return live_values[key]
    return BY_KEY[key]["default"]


def format_display_value(key, val):
    kind = BY_KEY[key]["type"]
    if kind == "bool":
        return "true" if val else "false"
    if kind == "vec2":
        return f"{val[0]:g}, {val[1]:g}"
    if kind == "int" and BY_KEY[key].get("map"):
        for name, num in BY_KEY[key]["map"].items():
            if num == val:
                return f"{name} ({val})"
    return str(val)


def build_dump(environ=None):
    overrides = load_overrides(environ)
    live = query_live_values(environ)
    items = []
    for opt in OPTIONS:
        key = opt["key"]
        entry = dict(opt)
        entry["value"] = effective_value(key, overrides, live, environ)
        entry["modified"] = setting_is_modified(key, overrides)
        items.append(entry)
    return {
        "hyprland_version": SCHEMA_DATA["hyprland_version"],
        "option_count": len(items),
        "modified_count": sum(1 for key in overrides if setting_is_modified(key, overrides)),
        "categories": CATEGORIES,
        "overrides_json": json_overrides_path(environ),
        "overrides_lua": lua_overrides_path(environ),
        "live": bool(live),
        "options": items,
    }


def read_setting(key, environ=None):
    """Effective value of KEY as Settings -> Advanced shows it (#501).

    Returns {"key", "value", "modified", "default"}. Top-level Settings panels use this so
    they read the same hyprland-settings.json overrides and live values as Advanced.
    """
    if key not in BY_KEY:
        raise ValueError(f"unknown Hyprland option: {key!r}")
    overrides = load_overrides(environ)
    live = query_live_values(environ)
    return {
        "key": key,
        "value": effective_value(key, overrides, live, environ),
        "modified": setting_is_modified(key, overrides),
        "default": BY_KEY[key]["default"],
    }


def read_settings(keys, environ=None):
    """read_setting for several keys, querying live values once (#501)."""
    for key in keys:
        if key not in BY_KEY:
            raise ValueError(f"unknown Hyprland option: {key!r}")
    overrides = load_overrides(environ)
    live = query_live_values(environ)
    return {
        key: {
            "key": key,
            "value": effective_value(key, overrides, live, environ),
            "modified": setting_is_modified(key, overrides),
            "default": BY_KEY[key]["default"],
        }
        for key in keys
    }


def set_setting(key, value, environ=None):
    """Save KEY as an override, regenerate the Lua overrides, and reload Hyprland (#501).

    Same validation, atomic writes, and symlink refusal as `hyprland-settings.py set`.
    Returns (normalized_value, reloaded).
    """
    norm = validate_value(key, value)
    overrides = load_overrides(environ)
    before = dict(overrides)
    overrides[key] = norm
    save_overrides(overrides, environ)
    sync_cursor_theme(before, overrides, environ)
    return norm, reload_hyprland(environ)


def reset_setting(key, environ=None):
    """Remove the override for KEY so the shipped value applies again (#501).

    Writes and reloads only when KEY was overridden. Returns (removed, reloaded).
    """
    if key not in BY_KEY:
        raise ValueError(f"unknown Hyprland option: {key!r}")
    overrides = load_overrides(environ)
    if key not in overrides:
        return False, False
    before = dict(overrides)
    del overrides[key]
    save_overrides(overrides, environ)
    sync_cursor_theme(before, overrides, environ)
    return True, reload_hyprland(environ)


# Reduced Effects / Low-Power preset (#531).
#
# The preset is a layer, not a set of overrides: its state lives in its own file,
# ~/.config/demiarch/reduced-effects.json ({"enabled": true|false}), and user-settings.lua
# applies it after the saved overrides on every Hyprland start and reload. While it is on,
# blur, shadows, wobble, all animations, and the continuous borderangle loop are off, and
# demiarch-bar pauses its own border rotation. hyprland-settings.json is never changed, so
# turning the preset off brings back exactly the values that applied before (saved overrides
# or the shipped defaults).
REDUCED_EFFECTS_KEYS = (
    "decoration:blur:enabled",
    "decoration:shadow:enabled",
    "decoration:wobble:enabled",
    "animations:enabled",
)


def reduced_effects_path(environ=None):
    return os.path.join(config_dir(environ), "reduced-effects.json")


def reduced_effects_enabled(environ=None):
    """True when the preset is on. A missing, unreadable, or symlinked file means off."""
    path = reduced_effects_path(environ)
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("enabled") is True


def reload_bar(environ=None):
    """Ask a running demiarch-bar to reload its settings in place (SIGUSR2). Never raises."""
    script = os.path.join(HERE, "bar.sh")
    if not os.path.isfile(script):
        return False
    env = os.environ if environ is None else environ
    try:
        res = subprocess.run(
            ["bash", script, "reload"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=env,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def sync_cursor_trails(environ=None):
    # Stop optional cursor trails under Reduced Effects, or restore the saved choice.
    env = os.environ if environ is None else environ
    roots = [HERE]
    if env.get("DEMIARCH_ROOT"):
        roots.append(os.path.join(env["DEMIARCH_ROOT"], "desktops", "shared", "hypr"))
    command = shutil.which("demiarch")
    if command:
        base = os.path.dirname(os.path.dirname(os.path.realpath(command)))
        roots.append(os.path.join(base, "desktops", "shared", "hypr"))
    roots.append("/usr/local/lib/demiarch/desktops/shared/hypr")
    directory = next((d for d in roots if os.path.isfile(os.path.join(d, "cursor_trails_daemon.py"))), None)
    if directory is None:
        return
    # Leave users who have never enabled trails untouched.
    runtime = env.get("XDG_RUNTIME_DIR", "")
    if (not os.path.lexists(os.path.join(config_dir(environ), "cursor-trails.json"))
            and not (runtime and os.path.lexists(os.path.join(runtime, "demiarch-cursor-trails.lock")))):
        return
    added = directory not in sys.path
    previous = sys.dont_write_bytecode
    if added:
        sys.path.insert(0, directory)
    try:
        sys.dont_write_bytecode = True
        import cursor_trails_daemon
        cursor_trails_daemon.sync(environ)
    except Exception as err:
        # An optional effect must not undo the saved Reduced Effects choice.
        print(f"hyprland-settings: could not update cursor trails: {err}", file=sys.stderr)
    finally:
        sys.dont_write_bytecode = previous
        if added and directory in sys.path:
            sys.path.remove(directory)


def set_reduced_effects(enabled, environ=None):
    """Turn the preset on or off. Returns (enabled, changed, hyprland_reloaded)."""
    enabled = bool(enabled)
    path = reduced_effects_path(environ)
    _check_not_symlink(path)
    if reduced_effects_enabled(environ) == enabled:
        return enabled, False, False
    _atomic_write(path, json.dumps({"enabled": enabled}, indent=2) + "\n")
    if enabled:
        shared = sys.modules.get("demiarch_gtk")
        if shared is not None:
            shared.finish_setting_animations()
    reloaded = reload_hyprland(environ)
    reload_bar(environ)
    sync_cursor_trails(environ)
    return enabled, True, reloaded


def reduced_effects_status(environ=None):
    overrides = load_overrides(environ)
    live = query_live_values(environ)
    return {
        "enabled": reduced_effects_enabled(environ),
        "state_file": reduced_effects_path(environ),
        "disables": list(REDUCED_EFFECTS_KEYS) + ["borderangle loop", "bar border rotation"],
        "saved": {
            key: {
                "value": effective_value(key, overrides, live, environ),
                "modified": setting_is_modified(key, overrides),
            }
            for key in REDUCED_EFFECTS_KEYS
        },
    }


def reduced_effects_cli(rest, environ=None):
    """reduced-effects [status|on|off|toggle] [--json]"""
    as_json = "--json" in rest
    pos = [a for a in rest if a != "--json"]
    action = pos[0] if pos else "status"
    if len(pos) > 1 or action not in ("status", "on", "off", "toggle"):
        print(
            "hyprland-settings: usage: reduced-effects [status|on|off|toggle] [--json]",
            file=sys.stderr,
        )
        return 1
    try:
        changed = False
        reloaded = False
        if action != "status":
            want = {"on": True, "off": False}.get(action)
            if want is None:
                want = not reduced_effects_enabled(environ)
            _enabled, changed, reloaded = set_reduced_effects(want, environ)
        info = reduced_effects_status(environ)
    except (ValueError, OSError) as err:
        print(f"hyprland-settings: {err}", file=sys.stderr)
        return 1
    info["changed"] = changed
    if as_json:
        print(json.dumps(info, indent=2))
    else:
        print("Reduced Effects / Low-Power: " + ("on" if info["enabled"] else "off"))
        if info["enabled"]:
            print("Blur, shadows, wobble, animations, and the borderangle loop are off.")
        if action != "status" and changed:
            print(
                "Hyprland reloaded."
                if reloaded
                else "Applies on the next Hyprland start or reload."
            )
    return 0

class _StatusSink:
    def set_status(self, _text, error=False):
        pass


def create_window(categories=None, keys=None, exclude_keys=(), host=None):
    """Build the Hyprland settings window, or one page's subset for the Settings window.

    Without arguments this is the standalone "Advanced" window, unchanged. With
    categories (schema category names) the same class renders only those categories,
    optionally limited to keys and without exclude_keys, as a plain vertical box
    with no category list, search or toolbar (#661, part 5). host receives its status
    messages. Returns (controller, Gtk); the embedded controller's widget is the box.
    """
    sys.path.insert(0, HERE)
    import demiarch_gtk as dg

    dg.init()
    from gi.repository import Gdk, Gtk

    class HyprlandSettingsWindow:
        def __init__(self):
            self.embedded = categories is not None
            self.page_categories = tuple(categories or ())
            self.only_keys = None if keys is None else set(keys)
            self.exclude_keys = set(exclude_keys)
            self.overrides = load_overrides()
            self.live_values = query_live_values()
            self.active_category = CATEGORIES[0]
            self.search_text = ""
            self.modified_only = False
            self.loading = True
            self.cat_badges = {}
            self.cat_rows = {}
            self.row_widgets = {}
            self.option_rows = {}
            if self.embedded:
                self._build_embedded()
                return

            self.win = dg.SettingsWindow(
                "Advanced",
                980,
                720,
                subtitle=f"All {len(OPTIONS)} Hyprland {SCHEMA_DATA['hyprland_version']} settings across {len(CATEGORIES)} categories",
            )
            self.win.add_header_button("Reset Category", self.on_reset_category)
            self.win.add_header_button("Reset All", self.on_reset_all)

            # Top toolbar: search + modified-only filter + live summary
            toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.search_entry = Gtk.SearchEntry()
            self.search_entry.set_placeholder_text("Search all 405 Hyprland settings by name, key, or description...")
            self.search_entry.connect("changed", self.on_search_changed)
            toolbar.pack_start(self.search_entry, True, True, 0)

            self.mod_toggle = Gtk.ToggleButton(label="Modified only")
            self.mod_toggle.connect("toggled", self.on_modified_toggled)
            toolbar.pack_start(self.mod_toggle, False, False, 0)

            self.count_label = Gtk.Label(label="", xalign=1)
            dg.style(self.count_label, "demiarch-badge")
            toolbar.pack_end(self.count_label, False, False, 0)

            self.win.content.pack_start(toolbar, False, False, 0)

            # Main split: left category sidebar + right scrollable option cards
            split = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            self.win.content.pack_start(split, True, True, 0)

            cat_scroll = Gtk.ScrolledWindow()
            cat_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            cat_scroll.set_size_request(210, -1)
            self.cat_list = Gtk.ListBox()
            self.cat_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
            self.cat_list.connect("row-selected", self.on_category_selected)
            cat_scroll.add(self.cat_list)
            split.pack_start(cat_scroll, False, False, 0)

            for cat in CATEGORIES:
                row = Gtk.ListBoxRow()
                row.category = cat
                rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                rbox.set_border_width(6)
                lbl = Gtk.Label(label=CATEGORY_LABELS.get(cat, cat.title()), xalign=0)
                dg.style(lbl, "name")
                rbox.pack_start(lbl, True, True, 0)
                badge = Gtk.Label(label="")
                dg.style(badge, "demiarch-badge")
                rbox.pack_end(badge, False, False, 0)
                row.add(rbox)
                self.cat_list.add(row)
                self.cat_badges[cat] = badge
                self.cat_rows[cat] = row

            self.opt_scroll = Gtk.ScrolledWindow()
            self.opt_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.opt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self.opt_box.set_border_width(2)
            self.opt_scroll.add(self.opt_box)
            split.pack_start(self.opt_scroll, True, True, 0)

            self.update_category_badges()
            self.cat_list.select_row(self.cat_rows[self.active_category])
            self.loading = False
            self.render_options()
            self.win.set_status(
                f"Loaded {len(OPTIONS)} Hyprland settings ({len(self.overrides)} modified)"
            )
            self.win.show_all()

        def _build_embedded(self):
            self.win = host if host is not None else _StatusSink()
            self.cat_badges = {}
            self.cat_rows = {}
            self.search_entry = None
            self.mod_toggle = None
            self.opt_scroll = None
            self.opt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self.widget = self.opt_box
            self.loading = False
            self.render_options()

        def update_category_badges(self):
            if self.embedded:
                return
            by_cat_total = {}
            by_cat_mod = {}
            for opt in GUI_OPTIONS:
                c = opt["category"]
                by_cat_total[c] = by_cat_total.get(c, 0) + 1
                if setting_is_modified(opt["key"], self.overrides):
                    by_cat_mod[c] = by_cat_mod.get(c, 0) + 1
            for cat, badge in self.cat_badges.items():
                mod = by_cat_mod.get(cat, 0)
                tot = by_cat_total.get(cat, 0)
                badge.set_text(f"{mod}/{tot}" if mod else str(tot))
            self.count_label.set_text(f"{len(OPTIONS)} settings · {sum(1 for key in self.overrides if setting_is_modified(key, self.overrides))} modified")

        def filtered_options(self):
            if self.embedded:
                return [
                    opt for opt in GUI_OPTIONS
                    if opt["category"] in self.page_categories
                    and (self.only_keys is None or opt["key"] in self.only_keys)
                    and opt["key"] not in self.exclude_keys
                ]
            q = self.search_text.strip().lower()
            out = []
            card_keys = tiling_card_keys()
            for opt in GUI_OPTIONS:
                if opt["key"] in card_keys:
                    continue
                if self.modified_only and not setting_is_modified(opt["key"], self.overrides):
                    continue
                if q:
                    hay = f"{opt['key']} {opt['label']} {opt['category']} {opt['description']}".lower()
                    if q not in hay:
                        continue
                elif not self.modified_only and opt["category"] != self.active_category:
                    continue
                out.append(opt)
            return out

        def _make_card(self, title, count):
            card = dg.SettingsCard(spacing=0)
            dg.style(card, "demiarch-card")
            # Header at the top of every card prevents controls from sitting at
            # adjacent bottom/top edges of neighboring cards (UI proximity rule).
            head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            title_lbl = Gtk.Label(label=title, xalign=0)
            dg.style(title_lbl, "name")
            head.pack_start(title_lbl, True, True, 0)
            cnt_lbl = Gtk.Label(label=f"{count} option{'s' if count != 1 else ''}")
            dg.style(cnt_lbl, "demiarch-badge")
            head.pack_end(cnt_lbl, False, False, 0)
            head.set_margin_bottom(8)
            head.set_margin_bottom(8)
            card.pack_start(head, False, False, 0)
            card.pack_start(dg.style(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL),
                                     "demiarch-setting-divider"), False, False, 0)
            self.opt_box.pack_start(card, False, False, 0)
            return card

        def render_options(self, preserve=False):
            guard = dg.preserve_scroll(self.opt_scroll if preserve else None)
            with guard:
                self.row_widgets.clear()
                for child in self.opt_box.get_children():
                    self.opt_box.remove(child)

                opts = self.filtered_options()
                if not opts:
                    empty_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                    dg.style(empty_card, "demiarch-card")
                    msg = (
                        "No modified Hyprland settings yet."
                        if self.modified_only and not self.search_text.strip()
                        else "No matching Hyprland settings."
                    )
                    lbl = Gtk.Label(label=msg, xalign=0)
                    dg.style(lbl, "demiarch-empty")
                    empty_card.pack_start(lbl, False, False, 0)
                    self.opt_box.pack_start(empty_card, False, False, 0)
                    self.opt_box.show_all()
                    return

                # Group options into sections (category + subsection)
                groups = []
                group_map = {}
                for opt in opts:
                    cat_title = CATEGORY_LABELS.get(opt["category"], opt["category"].title())
                    sub = opt.get("subsection") or ""
                    sec_title = f"{cat_title} · {sub.replace(':', ' › ')}" if sub else cat_title
                    if sec_title not in group_map:
                        group_map[sec_title] = []
                        groups.append((sec_title, group_map[sec_title]))
                    group_map[sec_title].append(opt)

                for sec_title, sec_opts in groups:
                    card = self._make_card(sec_title, len(sec_opts))
                    for idx, opt in enumerate(sec_opts):
                        if idx > 0:
                            card.pack_start(
                                dg.style(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL),
                                         "demiarch-setting-divider"),
                                False,
                                False,
                                0,
                            )
                        card.pack_start(self._build_option_row(opt), False, False, 0)

                self.opt_box.show_all()

        def _build_option_row(self, opt):
            key = opt["key"]
            val = effective_value(key, self.overrides, self.live_values)
            is_mod = setting_is_modified(key, self.overrides)

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            left.set_valign(Gtk.Align.CENTER)
            title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            lbl = Gtk.Label(label=opt["label"], xalign=0)
            lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
            lbl.set_tooltip_text(opt["label"])
            dg.style(lbl, "name")
            title_line.pack_start(lbl, False, False, 0)

            src_lbl = dg.make_setting_source_label("Hyprland")
            title_line.pack_start(src_lbl, False, False, 0)
            row.source_label = src_lbl
            row.setting_source = "Hyprland"

            key_lbl = Gtk.Label(label=key, xalign=0)
            key_lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
            key_lbl.set_tooltip_text(key)
            dg.style(key_lbl, "demiarch-empty", "demiarch-setting-description")
            title_line.pack_start(key_lbl, True, True, 0)

            if opt.get("deprecated"):
                dep_badge = Gtk.Label(label="Deprecated")
                dg.style(dep_badge, "demiarch-badge")
                title_line.pack_start(dep_badge, False, False, 0)

            left.pack_start(title_line, False, False, 0)

            desc = Gtk.Label(label=opt["description"], xalign=0)
            desc.set_line_wrap(True)
            desc.set_line_wrap_mode(2)  # Pango.WrapMode.WORD_CHAR
            desc.set_max_width_chars(44)
            dg.style(desc, "demiarch-empty")
            left.pack_start(desc, False, False, 0)
            row.pack_start(left, True, True, 0)

            widget = self._build_control(opt, val)

            rst = Gtk.Button(label="Reset")
            rst.set_tooltip_text(f"Reset {key} to default ({opt['default']})")
            rst.connect("clicked", lambda _b, k=key: self.reset_option(k))

            indicator = dg.setup_setting_row(row, left, lbl, desc, widget, rst)
            self.row_widgets[key] = (indicator, rst)
            self._set_row_modified(key, is_mod)
            if self.embedded:
                row.demiarch_hyprland_key = key
                self.option_rows[key] = row
            return row

        def _set_row_modified(self, key, modified, animate=False):
            pair = self.row_widgets.get(key)
            if pair is not None:
                indicator, rst = pair
                dg.set_setting_row_modified(indicator.row, indicator, rst, modified, animate)

        def _build_control(self, opt, val):
            key = opt["key"]
            kind = opt["type"]

            if kind == "bool":
                sw = Gtk.Switch()
                sw.set_active(bool(val))
                sw.set_valign(Gtk.Align.CENTER)
                sw.connect("notify::active", lambda w, _p, k=key: self.apply_option(k, w.get_active()))
                return sw

            if kind == "int" and opt.get("map"):
                combo = Gtk.ComboBoxText()
                items = sorted(opt["map"].items(), key=lambda kv: kv[1])
                active_idx = 0
                for idx, (name, num) in enumerate(items):
                    combo.append(str(num), f"{name} ({num})")
                    if num == val:
                        active_idx = idx
                combo.set_active(active_idx)
                combo.connect(
                    "changed",
                    lambda w, k=key: self.apply_option(k, int(w.get_active_id()))
                    if w.get_active_id() is not None
                    else None,
                )
                return combo

            if kind == "int":
                lo = opt.get("min", -1000000)
                hi = opt.get("max", 1000000)
                adj = Gtk.Adjustment(value=int(val), lower=lo, upper=hi, step_increment=1, page_increment=10)
                spin = Gtk.SpinButton(adjustment=adj, climb_rate=1, digits=0)
                spin.set_numeric(True)
                spin.set_width_chars(7)
                spin.connect("value-changed", lambda w, k=key: self.apply_option(k, w.get_value_as_int()))
                return spin

            if kind == "float":
                lo = opt.get("min", -100000.0)
                hi = opt.get("max", 100000.0)
                step = float_step(opt)
                adj = Gtk.Adjustment(
                    value=float(val), lower=lo, upper=hi, step_increment=step, page_increment=step * 10
                )
                spin = Gtk.SpinButton(
                    adjustment=adj, climb_rate=step, digits=float_spin_digits(opt, val)
                )
                spin.set_numeric(True)
                spin.set_width_chars(8)

                def on_float_changed(widget, k=key, option=opt):
                    widget.set_digits(float_spin_digits(option, widget.get_value()))
                    self.apply_option(k, round(widget.get_value(), 6))

                spin.connect("value-changed", on_float_changed)
                return spin

            if kind == "string" and opt.get("choices"):
                has_wildcard = any(c.endswith("*") for c in opt["choices"])
                combo = Gtk.ComboBoxText.new_with_entry() if has_wildcard else Gtk.ComboBoxText()
                active_idx = -1
                for idx, choice in enumerate(opt["choices"]):
                    if choice.endswith("*"):
                        continue
                    combo.append_text(choice)
                    if choice == val:
                        active_idx = idx
                if has_wildcard:
                    combo.get_child().set_text(str(val))
                    combo.get_child().connect(
                        "activate", lambda w, k=key: self.apply_option(k, w.get_text())
                    )
                elif active_idx >= 0:
                    combo.set_active(active_idx)
                combo.connect(
                    "changed",
                    lambda w, k=key: self.apply_option(k, w.get_active_text())
                    if w.get_active_text() is not None
                    else None,
                )
                return combo

            if kind in ("color", "gradient"):
                cbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                btn = Gtk.ColorButton()
                btn.set_use_alpha(True)
                first_tok = str(val).split()[0] if str(val).strip() else ""
                rgba_t = parse_color_rgba_floats(first_tok)
                if rgba_t:
                    rgba = Gdk.RGBA(*rgba_t)
                    btn.set_rgba(rgba)
                entry = Gtk.Entry()
                entry.set_width_chars(20 if kind == "gradient" else 16)
                entry.set_text(str(val))

                def on_color_set(cb, e=entry, k=key):
                    c = cb.get_rgba()
                    s = rgba_floats_to_str(c.red, c.green, c.blue, c.alpha)
                    e.set_text(s)
                    self.apply_option(k, s)

                btn.connect("color-set", on_color_set)
                entry.connect("activate", lambda w, k=key: self.apply_option(k, w.get_text()))
                cbox.pack_start(btn, False, False, 0)
                cbox.pack_start(entry, False, False, 0)
                return cbox

            if kind == "vec2":
                vbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                vmin = opt.get("vec2_min", [-100000.0, -100000.0])
                vmax = opt.get("vec2_max", [100000.0, 100000.0])
                adj_x = Gtk.Adjustment(value=float(val[0]), lower=vmin[0], upper=vmax[0], step_increment=1, page_increment=10)
                adj_y = Gtk.Adjustment(value=float(val[1]), lower=vmin[1], upper=vmax[1], step_increment=1, page_increment=10)
                sx = Gtk.SpinButton(adjustment=adj_x, climb_rate=1, digits=2)
                sy = Gtk.SpinButton(adjustment=adj_y, climb_rate=1, digits=2)
                sx.set_width_chars(6)
                sy.set_width_chars(6)
                sx.connect("value-changed", lambda _w, k=key, x=sx, y=sy: self.apply_option(k, [x.get_value(), y.get_value()]))
                sy.connect("value-changed", lambda _w, k=key, x=sx, y=sy: self.apply_option(k, [x.get_value(), y.get_value()]))
                vbox.pack_start(sx, False, False, 0)
                vbox.pack_start(Gtk.Label(label="×"), False, False, 0)
                vbox.pack_start(sy, False, False, 0)
                return vbox

            if kind == "font_weight":
                combo = Gtk.ComboBoxText.new_with_entry()
                for w in ("100", "200", "300", "400", "500", "600", "700", "800", "900", "normal", "bold"):
                    combo.append_text(w)
                combo.get_child().set_text(str(val))
                combo.get_child().connect("activate", lambda w, k=key: self.apply_option(k, w.get_text()))
                combo.connect(
                    "changed",
                    lambda w, k=key: self.apply_option(k, w.get_active_text())
                    if w.get_active_text()
                    else None,
                )
                return combo

            # string or css_gap
            entry = Gtk.Entry()
            entry.set_width_chars(18)
            entry.set_text(str(val))
            entry.connect("activate", lambda w, k=key: self.apply_option(k, w.get_text()))
            return entry

        def refresh_controls(self):
            """Redraw the option rows from self.overrides without writing anything back.

            Settings apps run as separate processes, so the Windows and Keyboard panels can
            change overrides while this window is open (#501). Rebuilding the rows picks
            those changes up. self.loading stays set while the new controls are built and
            shown, so a control that emits "changed" while it is set up cannot save.
            """
            was_loading = self.loading
            self.loading = True
            try:
                self.update_category_badges()
                self.render_options(preserve=True)
                self.opt_box.show_all()
            finally:
                self.loading = was_loading

        def apply_option(self, key, raw_value):
            if self.loading:
                return
            try:
                norm = validate_value(key, raw_value)
                # Reload first so overrides saved by another Settings panel since this
                # window opened (or since its last edit) are kept (#501).
                current = load_overrides()
                changed_elsewhere = current != self.overrides
                self.overrides = current
                before = dict(self.overrides)
                self.overrides[key] = norm
                save_overrides(self.overrides)
                sync_cursor_theme(before, self.overrides)
                reloaded = reload_hyprland()
                if changed_elsewhere or key == CURSOR_PLUGIN_ENABLED_KEY:
                    # Toggling demiarch-cursor can change the default Cursor Theme shown.
                    self.refresh_controls()
                else:
                    self.update_category_badges()
                self._set_row_modified(key, setting_is_modified(key, self.overrides), animate=True)
                suffix = " (Hyprland reloaded)" if reloaded else " (saved)"
                self.win.set_status(f"{key} = {format_display_value(key, norm)}{suffix}")
            except (ValueError, OSError) as err:
                self.win.set_status(str(err), error=True)

        def reset_option(self, key):
            try:
                # Reload first so overrides saved by another Settings panel are kept (#501).
                self.overrides = load_overrides()
                if key in self.overrides:
                    before = dict(self.overrides)
                    del self.overrides[key]
                    save_overrides(self.overrides)
                    sync_cursor_theme(before, self.overrides)
                    if reload_hyprland():
                        self.live_values = query_live_values()
                    message = f"Reset {key} to default"
                else:
                    message = f"{key} is already at its default"
                self.refresh_controls()
                self.win.set_status(message)
            except (ValueError, OSError) as err:
                self.win.set_status(str(err), error=True)

        def on_reset_category(self, _button):
            cat = self.active_category
            try:
                # Reload first so overrides saved by another Settings panel are kept, and
                # only the chosen category is reset (#501).
                self.overrides = load_overrides()
                removed = [k for k in list(self.overrides) if BY_KEY[k]["category"] == cat]
                if not removed:
                    self.refresh_controls()
                    self.win.set_status(
                        f"No modified settings in {CATEGORY_LABELS.get(cat, cat)}"
                    )
                    return
                before = dict(self.overrides)
                for k in removed:
                    del self.overrides[k]
                save_overrides(self.overrides)
                sync_cursor_theme(before, self.overrides)
                if reload_hyprland():
                    self.live_values = query_live_values()
                self.refresh_controls()
                self.win.set_status(f"Reset {len(removed)} setting(s) in {CATEGORY_LABELS.get(cat, cat)}")
            except (ValueError, OSError) as err:
                self.win.set_status(str(err), error=True)

        def on_reset_all(self, _button):
            # Reset All clears every override, including ones another Settings panel saved
            # while this window was open, so start from what is on disk (#501).
            try:
                self.overrides = load_overrides()
            except (ValueError, OSError) as err:
                self.win.set_status(str(err), error=True)
                return
            if not self.overrides:
                self.refresh_controls()
                self.win.set_status("All Hyprland settings are already at defaults")
                return
            count = len(self.overrides)
            before = dict(self.overrides)
            self.overrides.clear()
            try:
                save_overrides(self.overrides)
                sync_cursor_theme(before, self.overrides)
                if reload_hyprland():
                    self.live_values = query_live_values()
                self.refresh_controls()
                self.win.set_status(f"Reset all {count} modified Hyprland setting(s) to defaults")
            except (ValueError, OSError) as err:
                self.win.set_status(str(err), error=True)

        def on_category_selected(self, _listbox, row):
            if row is None:
                return
            self.active_category = row.category
            if not self.loading:
                self.render_options()

        def on_search_changed(self, entry):
            self.search_text = entry.get_text()
            self.render_options()

        def on_modified_toggled(self, toggle):
            self.modified_only = toggle.get_active()
            self.render_options()

    return HyprlandSettingsWindow(), Gtk


def run_gui():
    _ctrl, Gtk = create_window()
    Gtk.main()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        run_gui()
        return 0

    cmd = args[0]
    rest = args[1:]

    if cmd in ("-h", "--help"):
        print(__doc__.strip())
        return 0

    if cmd in ("reduced-effects", "reduced"):
        return reduced_effects_cli(rest)

    if cmd == "list":
        category = None
        if len(rest) == 2 and rest[0] == "--category":
            category = rest[1]
        elif rest:
            print("hyprland-settings: usage: list [--category CATEGORY]", file=sys.stderr)
            return 1
        for opt in OPTIONS:
            if category and opt["category"] != category:
                continue
            print(f"{opt['key']}\t{opt['type']}\t{opt['default']}")
        return 0

    if cmd == "status":
        as_json = "--json" in rest
        overrides = load_overrides()
        info = {
            "hyprland_version": SCHEMA_DATA["hyprland_version"],
            "option_count": len(OPTIONS),
            "category_count": len(CATEGORIES),
            "modified_count": sum(1 for key in overrides if setting_is_modified(key, overrides)),
            "overrides_json": json_overrides_path(),
            "overrides_lua": lua_overrides_path(),
        }
        if as_json:
            print(json.dumps(info, indent=2))
        else:
            print(
                f"Hyprland {info['hyprland_version']}: {info['option_count']} options "
                f"across {info['category_count']} categories ({info['modified_count']} modified)"
            )
            print(f"JSON: {info['overrides_json']}")
            print(f"Lua:  {info['overrides_lua']}")
        return 0

    if cmd == "migrate-tiling-layout":
        migrate_tiling_layout_keys(echo=True)
        return 0

    if cmd == "dump":
        print(json.dumps(build_dump(), indent=2))
        return 0

    if cmd == "get":
        overrides = load_overrides()
        live = query_live_values()
        if not rest:
            for k in sorted(overrides):
                print(f"{k}={format_display_value(k, overrides[k])}")
            return 0
        key = rest[0]
        if key not in BY_KEY:
            print(f"hyprland-settings: unknown option {key!r}", file=sys.stderr)
            return 1
        val = effective_value(key, overrides, live)
        print(val if not isinstance(val, bool) else ("true" if val else "false"))
        return 0

    if cmd == "set":
        dry_run = "--dry-run" in rest
        pos = [a for a in rest if a != "--dry-run"]
        if len(pos) != 2:
            print("hyprland-settings: usage: set KEY VALUE [--dry-run]", file=sys.stderr)
            return 1
        key, raw_val = pos
        if key.replace(".", ":") in tiling_card_keys():
            print(f"hyprland-settings: {key} {TILING_CARD_MESSAGE}", file=sys.stderr)
            return 2
        try:
            norm = validate_value(key, raw_val)
            overrides = load_overrides()
            overrides[key] = norm
            before = load_overrides()
            save_overrides(overrides, dry_run=dry_run)
            if not dry_run:
                sync_cursor_theme(before, overrides)
                reload_hyprland()
            print(f"{key}={format_display_value(key, norm)}")
            return 0
        except (ValueError, OSError) as err:
            print(f"hyprland-settings: {err}", file=sys.stderr)
            return 1

    if cmd == "reset":
        dry_run = "--dry-run" in rest
        pos = [a for a in rest if a != "--dry-run"]
        try:
            overrides = load_overrides()
            if not pos:
                overrides.clear()
            elif len(pos) == 2 and pos[0] == "--category":
                cat = pos[1]
                if cat not in CATEGORIES:
                    raise ValueError(f"unknown category: {cat!r}")
                overrides = {k: v for k, v in overrides.items() if BY_KEY[k]["category"] != cat}
            elif len(pos) == 1:
                key = pos[0]
                if key not in BY_KEY:
                    raise ValueError(f"unknown option: {key!r}")
                overrides.pop(key, None)
            else:
                print("hyprland-settings: usage: reset [KEY | --category CATEGORY] [--dry-run]", file=sys.stderr)
                return 1
            before = load_overrides()
            save_overrides(overrides, dry_run=dry_run)
            if not dry_run:
                sync_cursor_theme(before, overrides)
                reload_hyprland()
            return 0
        except (ValueError, OSError) as err:
            print(f"hyprland-settings: {err}", file=sys.stderr)
            return 1

    print(f"hyprland-settings: unknown command {cmd!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
