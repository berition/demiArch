"""Cursor trail presets and simulation (#568). Commands: demiarch cursor-trails."""
import argparse
import contextlib
import copy
import datetime
import fcntl
import json
import math
import os
import re
import stat
import struct
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.realpath(__file__))
BUILTIN_DIR = os.path.join(HERE, "cursor-trails")
DEFAULT_PRESET = "builtin:ribbon"
MODES = ("particles", "ribbon", "tether")
MAX_PRESET_BYTES = 16 * 1024
MAX_SPRITE_BYTES = 1024 * 1024
MAX_PARTICLES = 120
MAX_RIBBON_POINTS = 128
DEFAULT_FPS = 30
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")


class TrailError(Exception):
    def __init__(self, message):
        self.errors = list(message) if isinstance(message, (list, tuple)) else [str(message)]
        super().__init__("; ".join(self.errors))


def _num(lo, hi, default, description, integer=False):
    return {"type": "integer" if integer else "number", "minimum": lo, "maximum": hi,
            "default": default, "description": description}


SPRITE = {"type": "string", "minLength": 1, "maxLength": 255,
          "description": "Relative path to a PNG image inside the preset folder."}
SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "demiArch cursor trail preset",
    "type": "object",
    "additionalProperties": False,
    "required": ["version", "name", "mode"],
    "properties": {
        "version": {"type": "integer", "enum": [1]},
        "name": {"type": "string", "minLength": 1, "maxLength": 64},
        "mode": {"type": "string", "enum": list(MODES)},
        "colors": {"default": "theme", "oneOf": [
            {"type": "string", "enum": ["theme"]},
            {"type": "array", "minItems": 1, "maxItems": 8,
             "items": {"type": "string", "pattern": COLOR_RE.pattern}},
        ]},
        "size": _num(1, 32, 3, "Diameter of particles and tether points in logical pixels."),
        "opacity": _num(0.05, 1, 0.45, "Starting opacity."),
        "lifetime_ms": _num(100, 2000, 500, "Time before the trail fades, in milliseconds."),
        "particles": {"type": "object", "additionalProperties": False, "properties": {
            "shape": {"type": "string", "enum": ["dot", "star", "spark", "ember"], "default": "dot"},
            "density": _num(1, 100, 6, "Particles per 100 logical pixels of movement."),
            "drift": {"type": "array", "minItems": 2, "maxItems": 2,
                      "items": {"type": "number", "minimum": -500, "maximum": 500},
                      "default": [0, -8], "description": "Horizontal and vertical drift in logical pixels per second."},
            "gravity": _num(-1000, 1000, 12, "Vertical acceleration in logical pixels per second squared."),
            "sprite": SPRITE,
        }},
        "ribbon": {"type": "object", "additionalProperties": False, "properties": {
            "length": _num(10, 500, 90, "Maximum ribbon length in logical pixels."),
            "start_width": _num(1, 32, 5, "Width at the pointer in logical pixels."),
            "taper": _num(0, 1, 1, "0 keeps the width; 1 tapers to a point."),
        }},
        "tether": {"type": "object", "additionalProperties": False, "properties": {
            "points": _num(1, 32, 5, "Number of points behind the pointer.", integer=True),
            "length": _num(10, 500, 75, "Total tether length in logical pixels."),
            "slack": _num(0, 1, 0.4, "How far a point may lag before it is pulled."),
            "bounce": _num(0, 1, 0.1, "Spring bounce; 0 settles quickly."),
            "sprite": SPRITE,
        }},
    },
}


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _within(root, path):
    try:
        return os.path.commonpath([root, path]) == root and path != root
    except ValueError:
        return False


def _read(path, limit, root=None):
    """Read a bounded regular file without following a final symlink or blocking on a FIFO."""
    try:
        target = os.path.abspath(path)
        if root is not None:
            base = os.path.realpath(root)
            target = os.path.realpath(path)
            if not _within(base, target):
                raise TrailError("path or symlink leaves the preset folder")
        elif os.path.islink(target):
            target = os.path.realpath(target)
        fd = os.open(target, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise TrailError("not a regular file")
            if root is not None:
                actual = os.readlink(f"/proc/self/fd/{fh.fileno()}")
                if not _within(os.path.realpath(root), actual):
                    raise TrailError("path or symlink leaves the preset folder")
            if info.st_size > limit:
                raise TrailError(f"file is larger than {limit // 1024} KiB")
            data = fh.read(limit + 1)
            if len(data) > limit:
                raise TrailError(f"file is larger than {limit // 1024} KiB")
            return data
    except OSError as err:
        raise TrailError(err.strerror or str(err)) from err


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise TrailError(f"duplicate JSON field {key!r}")
        out[key] = value
    return out


def _constant(value):
    raise TrailError(f"invalid JSON number {value}")


def _json(data):
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    except UnicodeDecodeError as err:
        raise TrailError("file is not valid UTF-8") from err
    except json.JSONDecodeError as err:
        raise TrailError(f"invalid JSON at line {err.lineno}, column {err.colno}: {err.msg}") from err
    except (ValueError, RecursionError) as err:
        if isinstance(err, TrailError):
            raise
        raise TrailError("invalid or too deeply nested JSON") from err


class SpriteUnavailable(TrailError):
    """A sprite inside the preset folder cannot be used; renderers can draw dots."""


def _sprite(root, value):
    if (value.startswith("/") or "\\" in value or "\x00" in value
            or any(part in ("", ".", "..") for part in value.split("/"))):
        raise TrailError("must be a relative path inside the preset folder, without '.' or '..'")
    if not value.lower().endswith(".png"):
        raise TrailError("must name a PNG file")
    if root is None:
        raise TrailError("a preset folder is required to check the sprite")
    path = os.path.join(root, value)
    if not _within(os.path.realpath(root), os.path.realpath(path)):
        raise TrailError("path or symlink leaves the preset folder")
    try:
        data = _read(path, MAX_SPRITE_BYTES, root=root)
    except TrailError as err:
        if "leaves the preset folder" in str(err):
            raise
        raise SpriteUnavailable(str(err)) from err
    try:
        _check_png(data)
    except TrailError as err:
        raise SpriteUnavailable(str(err)) from err
    return data


def _check_png(data):
    if (len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n"
            or data[12:16] != b"IHDR" or data[8:12] != b"\x00\x00\x00\x0d"):
        raise TrailError("is not a PNG image")
    width, height = struct.unpack(">II", data[16:24])
    if not (1 <= width <= 512 and 1 <= height <= 512):
        raise TrailError("PNG sides must each be 1-512 pixels")
    pos, seen_data = 8, False
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        end = pos + 8 + length
        if end + 4 > len(data):
            break
        crc = struct.unpack(">I", data[end:end + 4])[0]
        if zlib.crc32(data[pos + 4:end]) & 0xFFFFFFFF != crc:
            raise TrailError("PNG has a corrupt chunk")
        if kind == b"IDAT":
            seen_data = True
        if kind == b"IEND":
            if seen_data and length == 0 and end + 4 == len(data):
                return
            break
        pos = end + 4
    raise TrailError("PNG is incomplete")


def _check(value, spec, where, errors):
    if "oneOf" in spec:
        for option in spec["oneOf"]:
            trial = []
            _check(value, option, where, trial)
            if not trial:
                return
        errors.append(f'{where}: must be "theme" or a list of 1-8 colors such as "#A0B0C0"')
        return
    kind = spec.get("type")
    valid = {
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "number": _finite(value),
        "integer": _finite(value) and isinstance(value, int),
    }.get(kind, True)
    if not valid:
        expected = {"object": "an object", "array": "a list", "string": "text",
                    "number": "a finite number", "integer": "an integer"}[kind]
        errors.append(f"{where}: must be {expected}")
        return
    if "enum" in spec and value not in spec["enum"]:
        choices = ", ".join(json.dumps(v) for v in spec["enum"])
        errors.append(f"{where}: must be one of {choices}")
        return
    if kind in ("number", "integer"):
        lo, hi = spec.get("minimum"), spec.get("maximum")
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            errors.append(f"{where}: must be between {lo} and {hi}")
    elif kind == "string":
        if len(value) < spec.get("minLength", 0) or len(value) > spec.get("maxLength", len(value)):
            errors.append(f"{where}: length must be {spec.get('minLength', 0)}-{spec['maxLength']} characters")
        elif "pattern" in spec and not re.fullmatch(spec["pattern"], value):
            errors.append(f"{where}: invalid format")
        elif where == "name" and (not value.strip() or not value.isprintable()):
            errors.append("name: must be printable text and not blank")
    elif kind == "array":
        lo, hi = spec.get("minItems", 0), spec.get("maxItems", len(value))
        if not lo <= len(value) <= hi:
            errors.append(f"{where}: must contain {lo}-{hi} items")
            return
        for i, item in enumerate(value):
            _check(item, spec["items"], f"{where}[{i}]", errors)
    elif kind == "object":
        props = spec["properties"]
        for key in spec.get("required", []):
            if key not in value:
                errors.append(f"{where + '.' if where else ''}{key}: required field is missing")
        for key, item in value.items():
            child = f"{where}.{key}" if where else str(key)
            if key not in props:
                errors.append(f"{child}: unknown field")
            else:
                _check(item, props[key], child, errors)


def defaults(preset):
    """Return a copy with default values filled in for omitted optional fields."""
    out = copy.deepcopy(preset)
    mode = out["mode"]
    for key, spec in SCHEMA["properties"].items():
        if "default" in spec and key not in out:
            out[key] = copy.deepcopy(spec["default"])
    section = out.setdefault(mode, {})
    for key, spec in SCHEMA["properties"][mode]["properties"].items():
        if "default" in spec and key not in section:
            section[key] = copy.deepcopy(spec["default"])
    return out


def validate(data, root=None, sprite_fallback=False):
    """Validate preset data and return it with defaults, or raise TrailError."""
    errors = []
    _check(data, SCHEMA, "", errors)
    if isinstance(data, dict):
        mode = data.get("mode")
        if isinstance(mode, str) and mode in MODES:
            for other in MODES:
                if other != mode and other in data:
                    errors.append(f"{other}: not allowed when mode is {mode!r}")
            section = data.get(mode)
            if isinstance(section, dict) and "sprite" in section and mode in ("particles", "tether"):
                sprite = section["sprite"]
                if isinstance(sprite, str) and 1 <= len(sprite) <= 255:
                    try:
                        _sprite(root, sprite)
                    except SpriteUnavailable as err:
                        if not sprite_fallback:
                            errors.append(f"{mode}.sprite: {err}")
                    except TrailError as err:
                        errors.append(f"{mode}.sprite: {err}")
    if errors:
        raise TrailError(errors)
    return defaults(data)


def load_file(path, sprite_fallback=False):
    path = os.path.abspath(path)
    root = os.path.dirname(path)
    ident = os.path.basename(path)
    if ident.endswith(".json"):
        ident = ident[:-5]
    if not ID_RE.fullmatch(ident):
        raise TrailError("file name must end in .json and start with a letter or digit; "
                         "use up to 64 letters, digits, dots, underscores or hyphens")
    if not os.path.basename(path).endswith(".json"):
        raise TrailError("file name must end in .json")
    return validate(_json(_read(path, MAX_PRESET_BYTES, root=root)), root=root,
                    sprite_fallback=sprite_fallback)


def recover_sprite_preset(entries, selected):
    """Let the overlay draw dots when only the selected preset's image is unusable."""
    if not isinstance(selected, str):
        return None
    matches = [key for key in (selected,) if key in entries] if ":" in selected else [
        key for key in (f"builtin:{selected}", f"user:{selected}") if key in entries]
    if len(matches) != 1 or entries[matches[0]]["valid"]:
        return None
    entry = entries[matches[0]]
    try:
        preset = load_file(entry["path"], sprite_fallback=True)
    except TrailError:
        return None
    mode = preset["mode"]
    if not preset[mode].get("sprite"):
        return None
    entries[matches[0]] = dict(entry, valid=True, name=preset["name"], mode=mode,
                               preset=preset, error=None)
    return matches[0]


def home_dir(environ=None):
    env = os.environ if environ is None else environ
    return env.get("HOME") or os.path.expanduser("~")


def _xdg(env, name, *fallback):
    value = env.get(name)
    # The XDG specification ignores empty and relative paths.
    if value and os.path.isabs(value):
        return value
    return os.path.join(home_dir(env), *fallback)


def paths(environ=None):
    env = os.environ if environ is None else environ
    config = os.path.join(_xdg(env, "XDG_CONFIG_HOME", ".config"), "demiarch")
    return {
        "builtin": BUILTIN_DIR,
        "user": os.path.join(_xdg(env, "XDG_DATA_HOME", ".local", "share"), "demiarch", "cursor-trails"),
        "settings": os.path.join(config, "cursor-trails.json"),
        "reduced_effects": os.path.join(config, "reduced-effects.json"),
        "log": os.path.join(_xdg(env, "XDG_STATE_HOME", ".local", "state"), "demiarch", "cursor-trails.log"),
    }


def discover(environ=None):
    locations = paths(environ)
    entries = {}
    for source in ("builtin", "user"):
        directory = locations[source]
        try:
            names = sorted(os.listdir(directory))
        except FileNotFoundError:
            continue
        except OSError as err:
            if source == "user":
                entries["user:"] = {"id": "user:", "source": source, "valid": False,
                                    "name": None, "mode": None, "path": directory,
                                    "error": f"cannot read preset folder: {err.strerror or err}"}
                continue
            raise TrailError(f"cannot read built-in presets: {err.strerror or err}") from err
        for filename in names:
            if not filename.endswith(".json"):
                continue
            ident = f"{source}:{filename[:-5]}"
            path = os.path.join(directory, filename)
            entry = {"id": ident, "source": source, "valid": False, "name": None,
                     "mode": None, "path": path, "error": None}
            try:
                preset = load_file(path)
                entry.update(valid=True, name=preset["name"], mode=preset["mode"], preset=preset)
            except TrailError as err:
                entry["error"] = str(err)
            entries[ident] = entry
    return entries


def resolve(entries, name):
    if ":" in name:
        matches = [name] if name in entries else []
    else:
        matches = [f"{source}:{name}" for source in ("builtin", "user") if f"{source}:{name}" in entries]
    if not matches:
        raise TrailError(f"unknown preset {name!r}; run demiarch cursor-trails list")
    if len(matches) > 1:
        raise TrailError(f"ambiguous preset {name!r}; use " + " or ".join(matches))
    entry = entries[matches[0]]
    if not entry["valid"]:
        raise TrailError(f"invalid preset {entry['id']}: {entry['error']}")
    return entry


def _is_path(value):
    return "/" in value or value.endswith(".json") or value in (".", "..")


def lookup(value, environ=None, allow_path=False):
    if allow_path and _is_path(value):
        return value, load_file(value)
    entry = resolve(discover(environ), value)
    return entry["id"], entry["preset"]


def _optional_json(path):
    try:
        os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as err:
        raise TrailError(err.strerror or str(err)) from err
    return _json(_read(path, MAX_PRESET_BYTES))


def _last_action(path):
    try:
        os.lstat(path)
    except FileNotFoundError:
        return None
    try:
        # Read only the end of the log; the log keeps the most recent actions.
        if os.path.islink(path):
            raise TrailError("log file is a symlink")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise TrailError("log is not a regular file")
            fh.seek(max(0, info.st_size - 16384))
            data = fh.read(16384)
        lines = [line for line in data.decode("utf-8", errors="replace").splitlines() if line.strip()]
        if not lines:
            return None
        try:
            value = json.loads(lines[-1])
        except (ValueError, RecursionError):
            return lines[-1]
        if isinstance(value, dict):
            return str(value.get("action", "unknown")) + (
                ": " + str(value["detail"]) if value.get("detail") else "")
        return lines[-1]
    except OSError as err:
        raise TrailError(err.strerror or str(err)) from err


def status(environ=None, runtime=True):
    locations = paths(environ)
    entries = discover(environ)
    warnings = []
    settings = {}
    try:
        raw = _optional_json(locations["settings"])
        if raw is not None:
            if not isinstance(raw, dict):
                raise TrailError("settings must be an object")
            settings = raw
    except TrailError as err:
        warnings.append(f"settings: {err}; using defaults")

    enabled = settings.get("enabled", False)
    if not isinstance(enabled, bool):
        warnings.append("settings.enabled: must be true or false; using false")
        enabled = False
    selected = settings.get("preset", DEFAULT_PRESET)
    chosen = selected
    try:
        if not isinstance(selected, str):
            raise TrailError("settings.preset: must be a preset ID")
        try:
            chosen = resolve(entries, selected)["id"]
        except TrailError as original:
            recovered = recover_sprite_preset(entries, selected)
            if recovered is None:
                raise
            chosen = recovered
            warnings.append(f"{original}; using dots")
    except TrailError as err:
        fallback = next((key for key in [DEFAULT_PRESET] + sorted(entries)
                         if key.startswith("builtin:") and key in entries and entries[key]["valid"]), None)
        chosen = fallback
        warnings.append(f"{err}; using {fallback or 'no preset'}")

    fps_limit = settings.get("fps", DEFAULT_FPS)
    if isinstance(fps_limit, bool) or not isinstance(fps_limit, int) or not 1 <= fps_limit <= 60:
        warnings.append("settings.fps: must be an integer between 1 and 60; using 30")
        fps_limit = DEFAULT_FPS

    reduced = False
    try:
        path = locations["reduced_effects"]
        if os.path.isfile(path) and not os.path.islink(path):
            value = _optional_json(path)
            reduced = isinstance(value, dict) and value.get("enabled") is True
    except TrailError:
        pass

    try:
        last = _last_action(locations["log"])
    except TrailError as err:
        last = None
        warnings.append(f"log: {err}")

    overrides = {}
    if "overrides" in settings:
        try:
            checked = _validate_saved({"overrides": settings["overrides"]})
            effective_preset(entries, chosen, checked["overrides"], sprite_fallback=True)
            overrides = checked["overrides"]
        except TrailError as err:
            warnings.append(f"settings.overrides: {err}; using preset values")

    reason = "disabled"
    if enabled:
        reason = "reduced-effects" if reduced else "not-available"
    result = {
        "enabled": enabled,
        "active": False,
        "reason": reason,
        "preset": chosen,
        "fps": 0,
        "fps_limit": fps_limit,
        "last_action": last,
        "warnings": warnings,
    }
    if overrides:
        result["overrides"] = overrides
    if runtime:
        daemon = {"running": False, "pid": None}
        if runtime_dir(environ):
            import cursor_trails_daemon
            daemon = cursor_trails_daemon.daemon_status(environ)
        result["daemon"] = {"running": daemon["running"], "pid": daemon["pid"]}
        if enabled and not reduced:
            if daemon["running"]:
                result["active"] = daemon.get("active") is True
                result["reason"] = daemon.get("reason", "starting")
                result["fps"] = daemon.get("fps", 0)
            elif not runtime_dir(environ) or not (os.environ if environ is None else environ).get(
                    "HYPRLAND_INSTANCE_SIGNATURE"):
                result["reason"] = "no-session"
            else:
                result["reason"] = "stopped"
    return result


def runtime_dir(environ=None):
    env = os.environ if environ is None else environ
    value = env.get("XDG_RUNTIME_DIR", "")
    return value if value and os.path.isabs(value) else None


# ─────────────────────────────────────────────────────────────── simulation ──
def initial_state(mode):
    return {"mode": mode, "cursor": None, "items": [], "carry": 0.0, "sequence": 0, "idle_ms": 0.0}


def _position(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or not all(_finite(v) and abs(v) <= 1e9 for v in value)):
        raise TrailError("position must be [x, y] with finite coordinates")
    return [float(value[0]), float(value[1])]


def _color(preset, index):
    colors = preset["colors"]
    return colors if colors == "theme" else colors[index % len(colors)]


def _spread(sequence, salt):
    value = (sequence * 2654435761 + salt * 2246822519 + 374761393) & 0xFFFFFFFF
    value ^= value >> 13
    value = (value * 1274126177) & 0xFFFFFFFF
    value ^= value >> 16
    return (value / 0xFFFFFFFF) * 2.0 - 1.0


def _advance_particle(item, seconds, gravity):
    item["x"] += item["vx"] * seconds
    item["y"] += item["vy"] * seconds + 0.5 * gravity * seconds * seconds
    item["vy"] += gravity * seconds


def _particles(state, preset, previous, current, distance, dt_ms):
    opts = preset["particles"]
    life = preset["lifetime_ms"]
    items = []
    for old in state["items"]:
        age = old["age_ms"] + dt_ms
        if age >= life:
            continue
        item = dict(old)
        item["age_ms"] = age
        _advance_particle(item, dt_ms / 1000.0, opts["gravity"])
        items.append(item)

    born = []
    if distance > 0:
        density = opts["density"] / 100.0
        carry = state["carry"]
        total = carry + distance * density
        count = int(math.floor(total + 1e-9))
        state["carry"] = max(0.0, total - count)
        first = max(1, count - MAX_PARTICLES + 1)
        for index in range(count, first - 1, -1):
            sequence = state["sequence"] + index - 1
            fraction = min(1.0, max(0.0, (index - carry) / (distance * density)))
            age = (1.0 - fraction) * dt_ms
            if age >= life:
                continue
            item = {
                "x": previous[0] + (current[0] - previous[0]) * fraction,
                "y": previous[1] + (current[1] - previous[1]) * fraction,
                "vx": opts["drift"][0] + 4.0 * _spread(sequence, 1),
                "vy": opts["drift"][1] + 4.0 * _spread(sequence, 2),
                "age_ms": age,
                "width": preset["size"],
                "color": _color(preset, sequence),
            }
            _advance_particle(item, age / 1000.0, opts["gravity"])
            born.append(item)
        state["sequence"] += count
    items = (born + items)[:MAX_PARTICLES]
    for item in items:
        item["opacity"] = preset["opacity"] * max(0.0, 1.0 - item["age_ms"] / life)
    state["items"] = items


def _ribbon(state, preset, previous, current, distance, dt_ms):
    opts = preset["ribbon"]
    life = preset["lifetime_ms"]
    old = []
    for point in state["items"]:
        age = point["age_ms"] + dt_ms
        if age < life:
            old.append(dict(point, age_ms=age))

    if distance > 0:
        if not old and previous is not None:
            old = [{"x": previous[0], "y": previous[1], "age_ms": 0.0}]
        points = [{"x": current[0], "y": current[1], "age_ms": 0.0}] + old
    else:
        points = old

    # Keep a bounded number of points while preserving the end of the ribbon.
    if len(points) > MAX_RIBBON_POINTS:
        last = len(points) - 1
        points = [points[round(i * last / (MAX_RIBBON_POINTS - 1))] for i in range(MAX_RIBBON_POINTS)]

    trimmed = []
    traveled = 0.0
    for point in points:
        if trimmed:
            before = trimmed[-1]
            segment = math.hypot(point["x"] - before["x"], point["y"] - before["y"])
            remaining = opts["length"] - traveled
            if segment > remaining:
                fraction = remaining / segment
                point = {
                    "x": before["x"] + (point["x"] - before["x"]) * fraction,
                    "y": before["y"] + (point["y"] - before["y"]) * fraction,
                    "age_ms": before["age_ms"] + (point["age_ms"] - before["age_ms"]) * fraction,
                }
                segment = remaining
            traveled += segment
        ratio = min(1.0, traveled / opts["length"])
        point["width"] = opts["start_width"] * (1.0 - opts["taper"] * ratio)
        point["opacity"] = preset["opacity"] * (1.0 - ratio) * max(0.0, 1.0 - state["idle_ms"] / life)
        point["color"] = _color(preset, len(trimmed))
        trimmed.append(point)
        if traveled >= opts["length"]:
            break
    state["items"] = trimmed if len(trimmed) > 1 and state["idle_ms"] < life else []


def _tether(state, preset, previous, current, distance, dt_ms):
    opts = preset["tether"]
    life = preset["lifetime_ms"]
    if state["idle_ms"] >= life:
        state["items"] = []
        return
    items = [dict(item) for item in state["items"]]
    if not items:
        if distance <= 0:
            return
        items = [{"x": previous[0], "y": previous[1], "vx": 0.0, "vy": 0.0}
                 for _ in range(opts["points"])]

    segment = opts["length"] / opts["points"]
    free = segment * opts["slack"]
    # Fixed substeps keep the spring stable. Very long gaps expire above.
    steps = max(1, math.ceil(min(dt_ms, 2000.0) / (1000.0 / 120.0)))
    h = dt_ms / 1000.0 / steps
    stiffness = 180.0
    critical = 2.0 * math.sqrt(stiffness)
    damping = critical * (1.0 - 0.8 * opts["bounce"])
    for sub in range(steps):
        fraction = (sub + 1) / steps
        start = previous if previous is not None else current
        leader = [start[0] + (current[0] - start[0]) * fraction,
                  start[1] + (current[1] - start[1]) * fraction]
        for item in items:
            dx, dy = leader[0] - item["x"], leader[1] - item["y"]
            dist = math.hypot(dx, dy)
            if dist > free and dist > 0 and h > 0:
                pull = (dist - free) * stiffness
                item["vx"] += dx / dist * pull * h
                item["vy"] += dy / dist * pull * h
            if h > 0:
                decay = math.exp(-damping * h)
                item["vx"] *= decay
                item["vy"] *= decay
                item["x"] += item["vx"] * h
                item["y"] += item["vy"] * h
                dx, dy = leader[0] - item["x"], leader[1] - item["y"]
                dist = math.hypot(dx, dy)
                if dist > segment:
                    ux, uy = dx / dist, dy / dist
                    item["x"] = leader[0] - ux * segment
                    item["y"] = leader[1] - uy * segment
                    # Remove velocity directed away from the leader.
                    away = -(item["vx"] * ux + item["vy"] * uy)
                    if away > 0:
                        item["vx"] += away * ux
                        item["vy"] += away * uy
                # Bounce can carry a point beyond the previous leader; keep it bounded.
                if abs(item["vx"]) < 0.01 and abs(item["vy"]) < 0.01:
                    item["vx"] = item["vy"] = 0.0
            leader = [item["x"], item["y"]]

    for index, item in enumerate(items):
        item["age_ms"] = state["idle_ms"]
        item["width"] = preset["size"]
        item["opacity"] = preset["opacity"] * max(0.0, 1.0 - state["idle_ms"] / life)
        item["color"] = _color(preset, index)
    state["items"] = items


def step(state, preset, position, dt_ms):
    """Advance a validated preset by dt_ms. Return a new state; never change the inputs.

    position is [x, y] in global logical coordinates, or None when the pointer is unavailable.
    Items are ordered from the newest or nearest the pointer to the oldest.
    """
    if not _finite(dt_ms) or dt_ms < 0:
        raise TrailError("dt_ms must be a finite number, zero or greater")
    current = _position(position) if position is not None else None
    mode = preset["mode"]
    if state is None or state.get("mode") != mode:
        state = initial_state(mode)
    else:
        state = dict(state)
    previous = state["cursor"]
    if current is None:
        if previous is None:
            return initial_state(mode)
        current = list(previous)

    distance = math.hypot(current[0] - previous[0], current[1] - previous[1]) if previous is not None else 0.0
    state["cursor"] = current
    if previous is None:
        return state
    state["idle_ms"] = 0.0 if distance > 0 else state["idle_ms"] + dt_ms
    if mode == "particles":
        _particles(state, preset, previous, current, distance, dt_ms)
    elif mode == "ribbon":
        _ribbon(state, preset, previous, current, distance, dt_ms)
    elif mode == "tether":
        _tether(state, preset, previous, current, distance, dt_ms)
    else:
        raise TrailError(f"unknown mode {mode!r}")
    return state


def simulate(preset, positions, dt_ms, state=None):
    """Apply a sequence of pointer positions separated by fixed time steps."""
    for position in positions:
        state = step(state, preset, position, dt_ms)
    return state if state is not None else initial_state(preset["mode"])


def preview(ident, preset):
    positions = [[float(i * 10), 0.0 if i < 5 else float((i - 4) * 3)] for i in range(10)]
    state = simulate(preset, positions, 1000.0 / DEFAULT_FPS)
    descriptions = {
        "particles": f'{preset.get("particles", {}).get("shape", "dot")} particles fade and drift behind the pointer',
        "ribbon": "a tapered line follows the pointer and fades",
        "tether": "a chain of points follows behind the pointer",
    }
    return {
        "id": ident,
        "name": preset["name"],
        "mode": preset["mode"],
        "description": descriptions[preset["mode"]],
        "points": len(state["items"]),
        "lifetime_ms": preset["lifetime_ms"],
        "colors": preset["colors"],
        "items": [{key: round(item[key], 2) for key in ("x", "y", "width", "opacity")}
                  for item in state["items"]],
    }


def clean(value):
    text = str(value)
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def _text(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _show_lines(preset):
    lines = []
    for key, value in preset.items():
        if isinstance(value, dict):
            for child, nested in value.items():
                lines.append(f"{key}.{child}={_text(nested)}")
        else:
            lines.append(f"{key}={_text(value)}")
    return lines


# ──────────────────────────────────────────────────────── saved settings ──
WRITE_COMMANDS = ("on", "off", "set", "config", "import", "edit", "remove", "reset")
FPS_SPEC = _num(1, 60, DEFAULT_FPS, "Maximum frames per second.", integer=True)
LOG_LIMIT = 20


def default_settings():
    return {"version": 1, "enabled": False, "preset": DEFAULT_PRESET,
            "fps": DEFAULT_FPS, "overrides": {}}


def _fallback(entries):
    return next((key for key in [DEFAULT_PRESET] + sorted(entries)
                 if key.startswith("builtin:") and key in entries and entries[key]["valid"]), None)


def _field(preset, key):
    """Return the container, field name and schema for an editable preset field."""
    props = SCHEMA["properties"]
    if key in ("name", "colors", "size", "opacity", "lifetime_ms"):
        return preset, key, props[key]
    mode = preset["mode"]
    fields = props[mode]["properties"]
    prefix = mode + "."
    child = key[len(prefix):] if key.startswith(prefix) else key
    if child in fields:
        return preset[mode], child, fields[child]
    allowed = ["name", "colors", "size", "opacity", "lifetime_ms"]
    allowed += [prefix + name for name in fields]
    raise TrailError(f"{key}: cannot edit this field; use " + ", ".join(allowed))


def _amount_field(preset):
    return "density" if preset["mode"] == "particles" else "length"


def apply_overrides(preset, overrides, root=None, sprite_fallback=False):
    """Apply saved overrides and validate the resulting preset."""
    if not isinstance(overrides, dict):
        raise TrailError("settings.overrides: must be an object")
    out = copy.deepcopy(preset)
    mode = out["mode"]
    for key, value in overrides.items():
        if key == "size":
            out["size"] = value
            if mode == "ribbon":
                out["ribbon"]["start_width"] = value
        elif key == "fade":
            out["lifetime_ms"] = value
        elif key == "amount":
            out[mode][_amount_field(out)] = value
        else:
            raise TrailError(f"settings.overrides.{key}: unknown field")
    return validate(out, root=root, sprite_fallback=sprite_fallback)


def settings_modified_rows(state, entries, preset, compare):
    """Compare effective cursor trail settings and each visible row with shipped defaults."""
    base = default_settings()
    entry = entries.get(base["preset"])
    default = effective_preset(entries, base["preset"], base["overrides"]) if entry else None

    def differs(key, value, shipped, kind=None):
        return compare(key, {key: value}, option={"type": kind, "default": shipped})

    def values(p):
        if p is None:
            return {"size": None, "amount": None, "fade": None}
        mode = p["mode"]
        return {
            "size": p["ribbon"]["start_width"] if mode == "ribbon" else p["size"],
            "amount": p[mode][_amount_field(p)],
            "fade": p["lifetime_ms"],
        }

    current_values, default_values = values(preset), values(default)
    flags = {
        "trails-enabled": differs("enabled", bool(state["enabled"]), base["enabled"], "bool"),
        "trails-preset": differs("preset", state["preset"], base["preset"]),
    }
    for key in ("size", "amount", "fade"):
        value, shipped = current_values[key], default_values[key]
        numeric = isinstance(value, (int, float)) and isinstance(shipped, (int, float))
        flags["trails-" + key] = differs(
            key, value, shipped, "float" if numeric else None)
    modified = (
        flags["trails-enabled"]
        or flags["trails-preset"]
        or differs("fps", state["fps_limit"], base["fps"], "int")
        or differs("preset-settings", preset, default)
    )
    return modified, flags


def settings_modified(state, entries, preset):
    """Compare effective cursor trail settings with the shipped defaults."""
    base = default_settings()
    entry = entries.get(base["preset"])
    default = effective_preset(entries, base["preset"], base["overrides"]) if entry else None
    return (
        state["enabled"] != base["enabled"]
        or state["preset"] != base["preset"]
        or state["fps_limit"] != base["fps"]
        or preset != default
    )


def effective_preset(entries, ident, overrides, sprite_fallback=False):
    if ident is None:
        raise TrailError("no usable preset")
    entry = entries[ident]
    return apply_overrides(entry["preset"], overrides, root=os.path.dirname(entry["path"]),
                           sprite_fallback=sprite_fallback)


def _validate_saved(raw):
    out = default_settings()
    if not isinstance(raw, dict):
        raise TrailError("settings must be an object")
    errors = []
    for key, value in raw.items():
        if key not in out:
            errors.append(f"settings.{key}: unknown field")
        elif key == "version":
            if isinstance(value, bool) or not isinstance(value, int) or value != 1:
                errors.append("settings.version: must be 1")
        elif key == "enabled":
            if not isinstance(value, bool):
                errors.append("settings.enabled: must be true or false")
        elif key == "preset":
            if not isinstance(value, str):
                errors.append("settings.preset: must be a preset ID")
        elif key == "fps":
            _check(value, FPS_SPEC, "settings.fps", errors)
        elif key == "overrides":
            if not isinstance(value, dict):
                errors.append("settings.overrides: must be an object")
            else:
                props = SCHEMA["properties"]
                specs = {
                    "size": props["size"],
                    "fade": props["lifetime_ms"],
                    "amount": {"type": "number", "minimum": 1, "maximum": 500},
                }
                for name, item in value.items():
                    if name not in specs:
                        errors.append(f"settings.overrides.{name}: unknown field")
                    else:
                        _check(item, specs[name], "settings.overrides." + name, errors)
        out[key] = copy.deepcopy(value)
    if errors:
        raise TrailError(errors)
    return out


def saved_config(environ=None):
    """Return the complete saved settings, including whether a file exists."""
    path = paths(environ)["settings"]
    return {"exists": os.path.lexists(path), "settings": _saved(path)}


def _saved(path):
    if not os.path.lexists(path):
        return default_settings()
    try:
        return _validate_saved(_json(_read(path, MAX_PRESET_BYTES)))
    except TrailError as err:
        raise TrailError([f"settings: {e}" for e in err.errors]
                         + ["run demiarch cursor-trails reset to restore default settings"]) from err


def _check_write(path):
    directory = os.path.dirname(path)
    if os.path.islink(directory):
        raise TrailError("refusing to write through a symlinked folder")
    if os.path.lexists(directory) and not os.path.isdir(directory):
        raise TrailError("destination folder is not a directory")
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode):
        raise TrailError("refusing to write through a symlink")
    if not stat.S_ISREG(info.st_mode):
        raise TrailError("destination is not a regular file")


def _atomic_write(path, content):
    """Write bytes to a temporary file in the same folder, then replace the target."""
    if isinstance(content, str):
        content = content.encode("utf-8")
    _check_write(path)
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".cursor-trails.", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        _check_write(path)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _dump(value):
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


@contextlib.contextmanager
def _write_lock(locations, blocking=True):
    # One lock covers settings, user presets and the log. Dry runs never take it.
    directory = os.path.dirname(locations["log"])
    _check_write(locations["log"])
    os.makedirs(directory, mode=0o700, exist_ok=True)
    # Use a dedicated file: the settings adapter locks the shared state directory.
    dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open("cursor-trails.lock",
                     os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                     0o600, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise TrailError("invalid cursor trails lock file")
        fcntl.flock(fd, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _log_entries(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return []
    if stat.S_ISLNK(info.st_mode):
        raise TrailError("log file is a symlink")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise TrailError("log is not a regular file")
        fh.seek(max(0, info.st_size - 65536))
        data = fh.read(65536)
    entries = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except (ValueError, RecursionError):
            value = None
        if not isinstance(value, dict):
            value = {"action": line}
        entries.append(value)
    return entries[-LOG_LIMIT:]


def _log_line(entry):
    parts = [str(entry[key]) for key in ("time", "action") if entry.get(key)]
    if entry.get("detail"):
        parts.append(str(entry["detail"]))
    if entry.get("result"):
        parts.append(str(entry["result"]))
    return "\t".join(parts)


def _parse_value(text, spec):
    if spec.get("type") == "string":
        if text.startswith('"'):
            try:
                value = _json(text.encode("utf-8"))
            except TrailError:
                return text
            return value
        return text
    if text == "theme" and "oneOf" in spec:
        return text
    try:
        return _json(text.encode("utf-8"))
    except TrailError:
        # Let the preset validator describe the expected value and its range.
        return text


def _change(changes, field, before, after):
    changes.append({"field": field, "before": before, "after": after})


def _user_entry(entries, name, removing=False):
    if not removing:
        entry = resolve(entries, name)
    else:
        if ":" in name:
            matches = [name] if name in entries else []
        else:
            matches = [f"{source}:{name}" for source in ("builtin", "user")
                       if f"{source}:{name}" in entries]
        if len(matches) != 1:
            if matches:
                raise TrailError(f"ambiguous preset {name!r}; use " + " or ".join(matches))
            raise TrailError(f"unknown preset {name!r}; run demiarch cursor-trails list")
        entry = entries[matches[0]]
    if entry["source"] != "user":
        raise TrailError(f'{entry["id"]}: built-in presets cannot be changed or removed; '
                         f'copy it with demiarch cursor-trails import {entry["id"]} --name my-trail')
    return entry


def _sprite_destination(root, sprite, data):
    """Return True if the sprite must be copied; reuse an identical existing image."""
    parts = sprite.split("/")
    current = root
    for index, part in enumerate(parts):
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise TrailError(f"sprite {sprite}: destination contains a symlink")
        if os.path.lexists(current):
            last = index == len(parts) - 1
            if not last and not os.path.isdir(current):
                raise TrailError(f"sprite {sprite}: destination folder is not a directory")
    if os.path.lexists(current):
        existing = _read(current, MAX_SPRITE_BYTES, root=root)
        if existing != data:
            raise TrailError(f"sprite {sprite}: a different image already exists; "
                             "rename the sprite path before importing")
        return False
    return True


def _prepare(args, environ=None):
    locations = paths(environ)
    action = args.command
    entries = discover(environ)
    current = status(environ)
    changes = []
    operations = []  # (kind, path, content)

    _check_write(locations["log"])
    _log_entries(locations["log"])
    expected = getattr(args, "expected_config", None)
    if expected is not None and saved_config(environ) != expected:
        raise TrailError("cursor trail settings were changed elsewhere; nothing was changed")

    if action == "reset":
        _check_write(locations["settings"])
        before = current
        settings = default_settings()
        # Reset also repairs a damaged settings file by writing the defaults.
        operations.append(("write", locations["settings"], _dump(settings)))
        _change(changes, "enabled", before["enabled"], False)
        _change(changes, "preset", before["preset"], DEFAULT_PRESET)
        _change(changes, "fps", before["fps_limit"], DEFAULT_FPS)
        _change(changes, "overrides", before.get("overrides", {}), {})
        changes[:] = [c for c in changes if c["before"] != c["after"]]
        enabled = False
    else:
        original = _saved(locations["settings"])
        settings = copy.deepcopy(original)
        selected = current["preset"]

        if action in ("on", "off"):
            settings["enabled"] = action == "on"
            if settings["enabled"] and selected is None:
                raise TrailError("no usable preset")

        elif action == "restore":
            settings = _validate_saved(args.settings)
            _check_write(locations["settings"])
            if args.settings_exists:
                operations.append(("write", locations["settings"], _dump(settings)))
            elif os.path.lexists(locations["settings"]):
                operations.append(("remove", locations["settings"], None))

        elif action == "set":
            entry = resolve(entries, args.preset)
            settings["preset"] = entry["id"]
            kept = {}
            for key, value in settings["overrides"].items():
                try:
                    effective_preset(entries, entry["id"], {key: value})
                except TrailError:
                    continue  # Clear overrides that do not fit the newly selected preset.
                kept[key] = value
            settings["overrides"] = kept
            if original["preset"] != settings["preset"] or not os.path.lexists(locations["settings"]):
                operations.append(("write", locations["settings"], None))

        elif action == "config":
            key = args.key
            if key not in ("size", "amount", "fade", "fps"):
                raise TrailError(f"{key}: unknown setting; use size, amount, fade or fps")
            if selected is None:
                raise TrailError("no usable preset")
            preset = entries[selected]["preset"]
            props = SCHEMA["properties"]
            specs = {
                "size": props["size"],
                "fade": props["lifetime_ms"],
                "amount": props[preset["mode"]]["properties"][_amount_field(preset)],
                "fps": FPS_SPEC,
            }
            if args.value == "default":
                if key == "fps":
                    settings["fps"] = DEFAULT_FPS
                else:
                    settings["overrides"].pop(key, None)
            else:
                value = _parse_value(args.value, specs[key])
                if key == "fps":
                    errors = []
                    _check(value, FPS_SPEC, "fps", errors)
                    if errors:
                        raise TrailError(errors)
                    settings["fps"] = value
                else:
                    settings["overrides"][key] = value
            effective_preset(entries, selected, settings["overrides"])

        elif action == "import":
            if _is_path(args.preset):
                preset = load_file(args.preset)
                source_path = os.path.abspath(args.preset)
                ident = os.path.basename(source_path)[:-5]
            else:
                source = resolve(entries, args.preset)
                preset = copy.deepcopy(source["preset"])
                source_path = source["path"]
                ident = source["id"].split(":", 1)[1]
            if args.name is not None:
                ident = args.name
            if not ID_RE.fullmatch(ident):
                raise TrailError("preset ID must start with a letter or digit and use up to "
                                 "64 letters, digits, dots, underscores or hyphens")
            source_root = os.path.dirname(source_path)
            preset = validate(preset, root=source_root)
            root = locations["user"]
            target = os.path.join(root, ident + ".json")
            if os.path.lexists(target):
                raise TrailError(f"user:{ident} already exists; choose another ID with --name")
            _check_write(target)
            mode = preset["mode"]
            sprite = preset[mode].get("sprite")
            if sprite is not None:
                data = _read(os.path.join(source_root, sprite), MAX_SPRITE_BYTES, root=source_root)
                if _sprite_destination(root, sprite, data):
                    operations.append(("write", os.path.join(root, sprite), data))
            content = _dump(preset)
            if len(content.encode("utf-8")) > MAX_PRESET_BYTES:
                raise TrailError(f"file is larger than {MAX_PRESET_BYTES // 1024} KiB")
            operations.append(("write", target, content))
            _change(changes, f"user:{ident}", None, preset["name"])

        elif action == "edit":
            entry = _user_entry(entries, args.preset)
            _check_write(entry["path"])
            preset = copy.deepcopy(entry["preset"])
            container, field, spec = _field(preset, args.key)
            old = copy.deepcopy(container.get(field))
            if field == "sprite" and args.value == "null":
                container.pop("sprite", None)
                new = None
            else:
                new = _parse_value(args.value, spec)
                container[field] = new
            preset = validate(preset, root=locations["user"])
            name = field if container is preset else preset["mode"] + "." + field
            if old != new:
                content = _dump(preset)
                if len(content.encode("utf-8")) > MAX_PRESET_BYTES:
                    raise TrailError(f"file is larger than {MAX_PRESET_BYTES // 1024} KiB")
                operations.append(("write", entry["path"], content))
                _change(changes, entry["id"] + "." + name, old, new)
            if selected == entry["id"]:
                apply_overrides(preset, settings["overrides"], root=locations["user"])

        elif action == "remove":
            entry = _user_entry(entries, args.preset, removing=True)
            path = entry["path"]
            if os.path.islink(path):
                parent = os.path.dirname(path)
                if os.path.islink(parent):
                    raise TrailError("refusing to write through a symlinked folder")
                if os.path.isdir(path):
                    raise TrailError("destination is not a regular file")
            else:
                _check_write(path)
            operations.append(("remove", path, None))
            _change(changes, entry["id"], entry["name"] if entry["valid"] else "invalid", None)
            # A plain saved ID is resolved using the same rules as status.
            saved_matches = settings["preset"] == entry["id"]
            if ":" not in settings["preset"]:
                saved_matches = (entry["id"] == "user:" + settings["preset"]
                                 and "builtin:" + settings["preset"] not in entries)
            if saved_matches:
                fallback = _fallback(entries)
                if fallback is None:
                    raise TrailError("no built-in preset to fall back to")
                settings["preset"] = fallback
                kept = {}
                for key, value in settings["overrides"].items():
                    try:
                        effective_preset(entries, fallback, {key: value})
                    except TrailError:
                        continue
                    kept[key] = value
                settings["overrides"] = kept
        else:
            raise TrailError(f"unknown command {action}")

        for key in ("enabled", "preset", "fps"):
            if original[key] != settings[key]:
                _change(changes, key, original[key], settings[key])
        for key in ("size", "amount", "fade"):
            old = original["overrides"].get(key)
            new = settings["overrides"].get(key)
            if old != new:
                _change(changes, "overrides." + key, old, new)
        if action != "restore" and (
                original != settings or any(op[1] == locations["settings"] for op in operations)):
            operations = [op for op in operations if op[1] != locations["settings"]]
            _check_write(locations["settings"])
            content = _dump(_validate_saved(settings))
            operations.append(("write", locations["settings"], content))
        enabled = settings["enabled"]

    reduced = current["reason"] == "reduced-effects"
    if not reduced:
        try:
            path = locations["reduced_effects"]
            if os.path.isfile(path) and not os.path.islink(path):
                value = _optional_json(path)
                reduced = isinstance(value, dict) and value.get("enabled") is True
        except TrailError:
            pass
    would_run_before = current["enabled"] and not reduced
    would_run_after = enabled and not reduced
    daemon = "none"
    if not would_run_before and would_run_after:
        daemon = "start"
    elif would_run_before and not would_run_after:
        daemon = "stop"
    result = {"action": action, "dry_run": bool(args.dry_run),
              "changes": changes, "daemon": daemon}
    return result, operations


def _changes_text(changes):
    if not changes:
        return "unchanged"
    return "; ".join(f'{c["field"]}: {_text(c["before"])} -> {_text(c["after"])}' for c in changes)


def change_settings(args, environ=None):
    locations = paths(environ)
    # Validate before creating directories or taking a lock.
    result, operations = _prepare(args, environ)
    if args.dry_run:
        return result
    with _write_lock(locations):
        result, operations = _prepare(args, environ)
        undo = []
        try:
            for kind, path, content in operations:
                previous = None
                if len(operations) > 1:
                    if os.path.islink(path):
                        previous = ("link", os.readlink(path))
                    elif os.path.lexists(path):
                        previous = ("write", _read(path, max(MAX_PRESET_BYTES, MAX_SPRITE_BYTES)))
                    else:
                        previous = ("remove", None)
                if kind == "write":
                    _atomic_write(path, content)
                else:
                    os.unlink(path)
                if previous is not None:
                    undo.append((path, previous))
        except (OSError, TrailError):
            for path, (kind, previous) in reversed(undo):
                try:
                    if kind == "write":
                        _atomic_write(path, previous)
                    elif kind == "link":
                        if os.path.lexists(path):
                            os.unlink(path)
                        os.symlink(previous, path)
                    elif os.path.lexists(path):
                        os.unlink(path)
                except (OSError, TrailError):
                    pass
            raise
        if hasattr(args, "expected_config"):
            result["saved_config"] = saved_config(environ)
        detail = _changes_text(result["changes"])
        if len(detail) > 400:
            detail = detail[:397] + "..."
        entries = _log_entries(locations["log"])
        entry = {
            "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "action": args.command,
            "detail": detail,
            "result": "ok",
        }
        entries = (entries + [entry])[-LOG_LIMIT:]
        log_error = None
        try:
            _atomic_write(locations["log"], "".join(_text(item) + "\n" for item in entries))
        except (OSError, TrailError) as err:
            log_error = err
        # Leave users who have always kept trails off untouched.
        if runtime_dir(environ):
            import cursor_trails_daemon
            try:
                if (cursor_trails_daemon.should_run(environ)
                        or cursor_trails_daemon.daemon_status(environ)["running"]):
                    cursor_trails_daemon.sync(environ, retry=args.command == "on")
            except (OSError, TrailError) as err:
                raise TrailError(
                    f"change saved, but the background process could not be updated: {err}") from err
        if log_error is not None:
            raise TrailError(f"change saved, but the action log could not be written: {log_error}")
    return result



def parser():
    p = argparse.ArgumentParser(
        prog="demiarch cursor-trails", allow_abbrev=False,
        description="View and change optional cursor trails.")
    sub = p.add_subparsers(dest="command")
    for name, help_text in (
        ("status", "show whether cursor trails are on"),
        ("list", "list built-in and user presets"),
        ("show", "show a preset and its default values"),
        ("validate", "check a preset ID or a JSON file"),
        ("preview", "describe a preset using a sample movement"),
    ):
        command = sub.add_parser(name, help=help_text, allow_abbrev=False)
        if name in ("show", "preview"):
            command.add_argument("preset", metavar="PRESET")
        elif name == "validate":
            command.add_argument("preset", metavar="NAME|PATH")
        command.add_argument("--json", action="store_true", help="print JSON")
    command = sub.add_parser("log", help="show the last 20 saved actions", allow_abbrev=False)
    command.add_argument("--json", action="store_true", help="print JSON")
    for name, help_text, arguments in (
        ("on", "save that cursor trails are enabled", ()),
        ("off", "save that cursor trails are disabled", ()),
        ("set", "select a preset without changing whether trails are enabled", ("preset",)),
        ("config", "set size, amount, fade or fps; use default to clear an override", ("key", "value")),
        ("import", "copy a preset ID or JSON file into your presets", ("preset",)),
        ("edit", "change one field of your own preset", ("preset", "key", "value")),
        ("remove", "remove one of your own presets", ("preset",)),
        ("reset", "restore default settings and turn trails off; keep your presets", ()),
    ):
        command = sub.add_parser(name, help=help_text, allow_abbrev=False)
        for argument in arguments:
            command.add_argument(argument, metavar=argument.upper())
        if name == "import":
            command.add_argument("--name", metavar="ID", help="ID for the imported preset")
        command.add_argument("--dry-run", action="store_true", help="show the change without writing anything")
        command.add_argument("--json", action="store_true", help="print JSON")
    return p


def main(argv=None, environ=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] == "--json":
        argv = ["status"] + argv
    if argv == ["daemon"]:
        import cursor_trails_daemon
        return cursor_trails_daemon.main([])
    p = parser()
    # Also accept the global form: cursor-trails --json list.
    if len(argv) >= 2 and argv[0] == "status" and argv[1] == "--json" and len(argv) > 2:
        argv = argv[2:] + ["--json"]
    args = p.parse_args(argv)
    lines = []
    try:
        if args.command == "status":
            result = status(environ)
            lines = [
                "enabled=" + ("yes" if result["enabled"] else "no"),
                "active=" + ("yes" if result["active"] else "no"),
                f'reason={result["reason"]}',
                f'preset={result["preset"] or "none"}',
                f'fps={result["fps"]}',
                f'fps_limit={result["fps_limit"]}',
                "last_action=" + (result["last_action"] if result["last_action"] is not None else "none"),
            ]
            lines.insert(2, "daemon=" + ("running" if result["daemon"]["running"] else "stopped"))
            if result.get("overrides"):
                lines.insert(len(lines) - 1, "overrides=" + _text(result["overrides"]))
            lines += ["warning=" + warning for warning in result["warnings"]]
        elif args.command == "log":
            result = _log_entries(paths(environ)["log"])
            lines = [_log_line(entry) for entry in result] or ["last_action=none"]
        elif args.command in WRITE_COMMANDS:
            result = change_settings(args, environ)
            prefix = "dry-run\t" if args.dry_run else ""
            lines = [f'{prefix}{args.command}\t{_changes_text(result["changes"])}\tdaemon={result["daemon"]}']
        elif args.command == "list":
            result = [{key: value for key, value in entry.items() if key != "preset"}
                      for entry in discover(environ).values()]
            for entry in result:
                if entry["valid"]:
                    lines.append(f'{entry["id"]}\t{entry["mode"]}\t{entry["name"]}')
                else:
                    lines.append(f'{entry["id"]}\tinvalid\t{entry["error"]}')
        elif args.command == "show":
            _ident, result = lookup(args.preset, environ)
            lines = _show_lines(result)
        elif args.command == "validate":
            ident, preset = lookup(args.preset, environ, allow_path=True)
            result = {"valid": True, "preset": ident, "mode": preset["mode"]}
            lines = [f'valid\t{ident}\t{preset["mode"]}']
        else:
            ident, preset = lookup(args.preset, environ)
            result = preview(ident, preset)
            lines = [
                f'preview\t{ident}\t{result["mode"]}\t{result["description"]}',
                f'points={result["points"]} lifetime_ms={result["lifetime_ms"]} colors={_text(result["colors"])}',
            ]
        if args.command == "preview":
            for item in result["items"][:5]:
                lines.append(f'point x={item["x"]:.2f} y={item["y"]:.2f} '
                             f'width={item["width"]:.2f} opacity={item["opacity"]:.2f}')
    except (TrailError, OSError) as err:
        if isinstance(err, OSError):
            err = TrailError(err.strerror or str(err))
        errors = [clean(e) for e in err.errors]
        if args.json:
            print(_text({"error": "; ".join(errors), "errors": errors}))
        else:
            for error in errors:
                print(f"cursor-trails: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(_text(result))
    else:
        for line in lines:
            # Preserve tabs used as column separators.
            print("\t".join(clean(part) for part in line.split("\t")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
