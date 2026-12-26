#!/usr/bin/env python3
"""Tiling layout settings (#386): the Hyprland layout and its layout options.

Saved in ~/.config/demiarch/tiling-layout as "key=value" lines, one per choice that differs
from the default. mode-common.lua reads the file on every start and reload, so a change
applies as soon as Hyprland reloads. ~/.config/demiarch is the account's own folder, which
updates never replace, so the choices persist across updates.

Without a saved layout the layout is dwindle, Hyprland's own default. Installs that used the
earlier master default adopt dwindle unless a layout is saved here.

Keys are Hyprland's own option names (Hyprland 0.57.2):
  layout                                   dwindle (default), master, scrolling, monocle
  layout:single_window_aspect_ratio        W,H each 0..1000 (demiArch default 4,3)
  layout:single_window_aspect_ratio_tolerance  0..1 (default 0.1)
  dwindle:*, master:*, scrolling:*         see OPTIONS below
monocle has no layout options.

  tiling-layout.py status            layout and every option with its current value
  tiling-layout.py get [KEY]         the layout, one option, or all of them
  tiling-layout.py set KEY VALUE [--dry-run]
  tiling-layout.py reset [KEY] [--dry-run]   back to the default (all keys without KEY)
  tiling-layout.py dump              JSON for the settings window
  tiling-layout.py defaults          layout and every option with its default
"""
import json
import math
import os
import sys
import tempfile

LAYOUTS = ("dwindle", "master", "scrolling", "monocle")
DEFAULT_LAYOUT = "dwindle"


def opt(key, kind, default, label, desc, minimum=None, maximum=None, choices=None,
        demiarch=False, deprecated=False):
    return {
        "key": key, "kind": kind, "default": default, "label": label, "desc": desc,
        "min": minimum, "max": maximum, "choices": choices,
        "demiarch_default": demiarch, "deprecated": deprecated,
    }


OPTIONS = [
    opt("layout:single_window_aspect_ratio", "vec2", "4,3", "Single window aspect ratio",
        "Width,height ratio a lone tiled window is fitted to (0,0 turns it off).", 0, 1000,
        demiarch=True),
    opt("layout:single_window_aspect_ratio_tolerance", "float", "0.1",
        "Single window aspect ratio tolerance",
        "How far the screen ratio must be from the target before it applies.", 0, 1),

    opt("dwindle:force_split", "enum", "follow_mouse", "Force split",
        "Split direction for new windows.", choices=(("follow_mouse", "0"), ("left", "1"),
                                                     ("right", "2"))),
    opt("dwindle:preserve_split", "bool", "false", "Preserve split",
        "Keep a container's split direction no matter what happens to it."),
    opt("dwindle:smart_split", "bool", "false", "Smart split",
        "Choose the split direction from the pointer position on the window."),
    opt("dwindle:smart_resizing", "bool", "true", "Smart resizing",
        "Pick the resize direction from the pointer position on the window."),
    opt("dwindle:permanent_direction_override", "bool", "false", "Permanent direction override",
        "Keep a preselected split direction after the next window opens."),
    opt("dwindle:special_scale_factor", "float", "1", "Special workspace scale",
        "Scale of windows on the special workspace (deprecated by Hyprland).", 0, 1,
        deprecated=True),
    opt("dwindle:split_width_multiplier", "float", "1", "Split width multiplier",
        "Multiplier for the automatic split direction based on window size.", 0.1, 3),
    opt("dwindle:use_active_for_splits", "bool", "true", "Use active window for splits",
        "Prefer the active window over the pointer position when splitting."),
    opt("dwindle:default_split_ratio", "float", "1", "Default split ratio",
        "Split ratio for new windows; 1 splits evenly.", 0.1, 1.9),
    opt("dwindle:split_bias", "enum", "directional", "Split bias",
        "Which window receives the split ratio.", choices=(("directional", "0"), ("current", "1"))),
    opt("dwindle:precise_mouse_move", "bool", "false", "Precise mouse move",
        "Drop a window moved with the mouse more precisely where the pointer is."),

    opt("master:allow_small_split", "bool", "true", "Allow small split",
        "Allow extra master windows side by side.", demiarch=True),
    opt("master:special_scale_factor", "float", "1", "Special workspace scale",
        "Scale of windows on the special workspace (deprecated by Hyprland).", 0, 1,
        deprecated=True),
    opt("master:mfact", "float", "0.4", "Master size",
        "Share of the space taken by the master window.", 0, 1, demiarch=True),
    opt("master:new_status", "enum", "slave", "New window status",
        "Where a new window goes: master, the slave stack, or like the focused window.",
        choices=(("master",), ("slave",), ("inherit",))),
    opt("master:new_on_top", "bool", "false", "New window on top",
        "Put a new window at the top of the stack."),
    opt("master:new_on_active", "enum", "none", "New window next to active",
        "Place a new window before or after the focused one, or by New window on top.",
        choices=(("before",), ("after",), ("none",))),
    opt("master:orientation", "enum", "center", "Master orientation",
        "Where the master area sits.", demiarch=True,
        choices=(("left",), ("right",), ("top",), ("bottom",), ("center",))),
    opt("master:slave_count_for_center_master", "int", "3", "Slaves for centered master",
        "With orientation center, center the master only with at least this many slaves.",
        0, 10, demiarch=True),
    opt("master:center_master_fallback", "enum", "left", "Centered master fallback",
        "Master position while there are too few slaves to center it.",
        choices=(("left",), ("right",), ("top",), ("bottom",))),
    opt("master:center_ignores_reserved", "bool", "false", "Center ignores reserved areas",
        "Center the master on the whole monitor, ignoring bars."),
    opt("master:smart_resizing", "bool", "true", "Smart resizing",
        "Pick the resize direction from the pointer position on the window."),
    opt("master:drop_at_cursor", "bool", "true", "Drop at cursor",
        "Drop a dragged window where the pointer is."),
    opt("master:always_keep_position", "bool", "false", "Always keep position",
        "Keep the master in its position when no slave windows are open."),
    opt("master:focus_master_on_close", "bool", "false", "Focus master on close",
        "Focus the master window when a window closes."),

    opt("scrolling:fullscreen_on_one_column", "bool", "true", "Fullscreen on one column",
        "A single column fills the whole screen."),
    opt("scrolling:column_width", "float", "0.5", "Column width",
        "Default width of a column, as a share of the screen.", 0.1, 1.0),
    opt("scrolling:focus_fit_method", "enum", "fit", "Focus fit method",
        "How a focused column is brought into view.", choices=(("center", "0"), ("fit", "1"))),
    opt("scrolling:follow_focus", "enum", "1", "Follow focus",
        "0: focus never moves the tape. 1: focus may move it, clicks always do. 2: focus may.",
        choices=(("0",), ("1",), ("2",))),
    opt("scrolling:follow_min_visible", "float", "0.4", "Follow minimum visible",
        "Share of a focused window that must be visible for focus to follow it.", 0, 1),
    opt("scrolling:explicit_column_widths", "widths", "0.333, 0.5, 0.667, 1.0",
        "Explicit column widths",
        "Comma-separated widths that colresize +conf/-conf steps through."),
    opt("scrolling:direction", "enum", "right", "Scroll direction",
        "Direction in which new windows appear and the layout scrolls.",
        choices=(("left",), ("right",), ("up",), ("down",))),
    opt("scrolling:wrap_focus", "bool", "true", "Wrap focus",
        "Moving focus past the last column wraps to the first."),
    opt("scrolling:wrap_swapcol", "bool", "true", "Wrap column swap",
        "Moving a column past the last one wraps to the first."),
]
BY_KEY = {o["key"]: o for o in OPTIONS}

LAYOUT_DESC = {
    "dwindle": "Split each new window into the remaining space (default)",
    "master": "One master window with the other windows stacked beside it",
    "scrolling": "Columns in a row that scrolls sideways",
    "monocle": "One window at a time, filling the workspace",
}


def config_path():
    home = os.environ.get("HOME", "")
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(cfg, "demiarch", "tiling-layout")


def canon_key(key):
    key = (key or "").strip().replace(".", ":")
    if key in ("layout", "tiling-layout", "tiling_layout"):
        return "layout"
    return key


def fmt_num(value):
    if float(value).is_integer():
        return str(int(value))
    return ("%.6f" % value).rstrip("0").rstrip(".")


def number(text):
    try:
        value = float(text)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return value


class Invalid(Exception):
    pass


def normalize(key, value):
    """Return the canonical value for KEY, or raise Invalid."""
    value = (value or "").strip()
    if key == "layout":
        low = value.lower()
        if low in LAYOUTS:
            return low
        raise Invalid("invalid layout '%s' (expected: %s)" % (value, ", ".join(LAYOUTS)))
    o = BY_KEY.get(key)
    if o is None:
        raise Invalid("unknown layout option '%s'" % key)
    kind = o["kind"]
    if kind == "bool":
        low = value.lower()
        if low in ("true", "yes", "on", "1"):
            return "true"
        if low in ("false", "no", "off", "0"):
            return "false"
        raise Invalid("invalid %s value '%s' (expected: true or false)" % (key, value))
    if kind == "enum":
        low = value.lower()
        for choice in o["choices"]:
            if low in choice:
                return choice[0]
        names = ", ".join(c[0] for c in o["choices"])
        raise Invalid("invalid %s value '%s' (expected: %s)" % (key, value, names))
    if kind in ("int", "float"):
        num = number(value)
        if num is None or (kind == "int" and not num.is_integer()):
            raise Invalid("invalid %s value '%s' (expected a %s)" % (
                key, value, "whole number" if kind == "int" else "number"))
        if num < o["min"] or num > o["max"]:
            raise Invalid("invalid %s value '%s' (expected %s to %s)" % (
                key, value, fmt_num(o["min"]), fmt_num(o["max"])))
        return str(int(num)) if kind == "int" else fmt_num(num)
    if kind == "vec2":
        parts = [p.strip() for p in value.replace("x", ",").split(",")]
        nums = [number(p) for p in parts] if len(parts) == 2 else [None]
        if any(n is None or n < o["min"] or n > o["max"] for n in nums):
            raise Invalid("invalid %s value '%s' (expected width,height, each %s to %s)" % (
                key, value, fmt_num(o["min"]), fmt_num(o["max"])))
        return "%s,%s" % (fmt_num(nums[0]), fmt_num(nums[1]))
    if kind == "widths":
        parts = [p.strip() for p in value.split(",") if p.strip()]
        nums = [number(p) for p in parts]
        if not parts or any(n is None or n <= 0 for n in nums):
            raise Invalid("invalid %s value '%s' (expected comma-separated widths above 0)" % (
                key, value))
        return ", ".join(fmt_num(n) for n in nums)
    raise Invalid("unknown type for %s" % key)


def default_of(key):
    return DEFAULT_LAYOUT if key == "layout" else BY_KEY[key]["default"]


def read_saved():
    saved = {}
    try:
        # Do not follow a symlink planted at the settings path or its folder.
        if os.path.islink(os.path.dirname(config_path())):
            return saved
        fd = os.open(config_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return saved
    try:
        with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = canon_key(key)
                if key != "layout" and key not in BY_KEY:
                    continue
                try:
                    saved[key] = normalize(key, value)
                except Invalid:
                    continue
    except OSError:
        pass
    return saved


def current():
    saved = read_saved()
    data = {"layout": saved.get("layout", DEFAULT_LAYOUT)}
    for o in OPTIONS:
        data[o["key"]] = saved.get(o["key"], o["default"])
    return data


def write_saved(saved):
    path = config_path()
    if os.path.islink(os.path.dirname(path)):
        raise OSError("refusing to write through symlink %s" % os.path.dirname(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.islink(path):
        raise OSError("refusing to replace symlink %s" % path)
    lines = []
    if "layout" in saved:
        lines.append("layout=%s" % saved["layout"])
    for o in OPTIONS:
        if o["key"] in saved:
            lines.append("%s=%s" % (o["key"], saved[o["key"]]))
    fd, tmp = tempfile.mkstemp(prefix=".tiling-layout.", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("# demiArch tiling layout (#386). Read by mode-common.lua.\n")
            fh.write("".join(line + "\n" for line in lines))
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def cmd_set(key, value, dry):
    key = canon_key(key)
    try:
        new = normalize(key, value)
    except Invalid as err:
        print("tiling-layout: %s" % err, file=sys.stderr)
        return 1
    saved = read_saved()
    old = saved.get(key, default_of(key))
    if dry:
        if old == new:
            print("dry-run: %s is already %s; nothing would change" % (key, new))
        else:
            print("dry-run: would set %s from %s to %s and reload Hyprland" % (key, old, new))
        return 0
    if new == default_of(key):
        saved.pop(key, None)
    else:
        saved[key] = new
    write_saved(saved)
    print("%s: %s" % (key, new))
    return 0


def cmd_reset(key, dry):
    saved = read_saved()
    if key is None:
        if dry:
            print("dry-run: would reset the layout and every layout option to defaults "
                  "and reload Hyprland")
            return 0
        write_saved({})
        print("layout: %s (defaults)" % DEFAULT_LAYOUT)
        return 0
    key = canon_key(key)
    if key != "layout" and key not in BY_KEY:
        print("tiling-layout: unknown layout option '%s'" % key, file=sys.stderr)
        return 1
    if dry:
        print("dry-run: would reset %s to %s and reload Hyprland" % (key, default_of(key)))
        return 0
    saved.pop(key, None)
    write_saved(saved)
    print("%s: %s" % (key, default_of(key)))
    return 0


def print_all(values):
    print("layout: %s" % values["layout"])
    for o in OPTIONS:
        print("%s: %s" % (o["key"], values[o["key"]]))


def dump():
    values = current()
    options = []
    for o in OPTIONS:
        item = dict(o)
        item["choices"] = [c[0] for c in o["choices"]] if o["choices"] else None
        item["value"] = values[o["key"]]
        item["group"] = o["key"].split(":", 1)[0]
        options.append(item)
    return {
        "layout": values["layout"],
        "layouts": list(LAYOUTS),
        "layout_descriptions": LAYOUT_DESC,
        "default_layout": DEFAULT_LAYOUT,
        "options": options,
        "path": config_path(),
    }


def main(argv):
    try:
        return dispatch(argv)
    except OSError as err:
        print("tiling-layout: cannot save the layout settings: %s" % err, file=sys.stderr)
        return 1


def dispatch(argv):
    dry = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    cmd = args[0] if args else "status"
    if cmd in ("status", "defaults"):
        if cmd == "status":
            print_all(current())
        else:
            print_all({"layout": DEFAULT_LAYOUT, **{o["key"]: o["default"] for o in OPTIONS}})
        return 0
    if cmd == "dump":
        print(json.dumps(dump(), indent=2))
        return 0
    if cmd == "get":
        if len(args) == 1:
            print_all(current())
            return 0
        if len(args) != 2:
            print("tiling-layout: get takes at most one key", file=sys.stderr)
            return 1
        key = canon_key(args[1])
        if key != "layout" and key not in BY_KEY:
            print("tiling-layout: unknown layout option '%s'" % key, file=sys.stderr)
            return 1
        print(current()[key])
        return 0
    if cmd == "set":
        if len(args) != 3:
            print("tiling-layout: set needs a key and a value", file=sys.stderr)
            return 1
        return cmd_set(args[1], args[2], dry)
    if cmd == "reset":
        if len(args) > 2:
            print("tiling-layout: reset takes at most one key", file=sys.stderr)
            return 1
        return cmd_reset(args[1] if len(args) == 2 else None, dry)
    print(__doc__.split("  tiling-layout.py")[0].strip(), file=sys.stderr)
    print("usage: tiling-layout.py [status | get [KEY] | set KEY VALUE [--dry-run] | "
          "reset [KEY] [--dry-run] | dump | defaults]", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
