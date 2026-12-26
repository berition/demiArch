#!/usr/bin/env python3
"""Swap Caps Lock and Super (Windows) keys (#388).

Settings -> Keyboard and "keyboard.sh" save the choice in ~/.config/demiarch/caps-super-swap
("on" or "off"; off when the file is missing). ~/.config/demiarch is the account's own
folder, which updates never replace, so the choice persists across updates.

xkeyboard-config has no option that swaps Caps Lock and Super: caps:super only makes Caps Lock
an extra Super, and the Super keys stay Super. Hyprland 0.57.2 can load a full keymap from
input:kb_file instead, and ignores kb_layout, kb_variant and kb_options while it does. So when
the swap is on, mode-common.lua asks this script for a keymap ("render") built from the
keyboard settings in effect (layout, variant, model, rules and options), with the Caps Lock
key and the Super keys exchanged, and points input:kb_file at it. Every other kb_options
entry stays in effect because it is compiled into that keymap. When the swap is off, no
kb_file is set and Hyprland builds the keymap as before.

  caps-super-swap.py status            the saved choice and the last action
  caps-super-swap.py get               on or off
  caps-super-swap.py set on|off [--dry-run]
  caps-super-swap.py toggle [--dry-run]
  caps-super-swap.py last              the last recorded action
  caps-super-swap.py render [--layout L] [--variant V] [--model M] [--rules R]
                            [--options O] [--kb-file F]
                                       write the swapped keymap and print its path
  caps-super-swap.py keymap            the path of the swapped keymap
"""
import ctypes
import os
import re
import stat
import sys
import tempfile

DEFAULT = "off"


def config_dir():
    home = os.environ.get("HOME", "")
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(cfg, "demiarch")


def state_dir():
    home = os.environ.get("HOME", "")
    st = os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state")
    return os.path.join(st, "demiarch")


def config_path():
    return os.path.join(config_dir(), "caps-super-swap")


def keymap_path():
    return os.path.join(config_dir(), "caps-super-swap.keymap")


def last_path():
    return os.path.join(state_dir(), "caps-super-swap-last")


def normalize(value):
    low = (value or "").strip().lower()
    if low in ("on", "true", "yes", "1", "enabled"):
        return "on"
    if low in ("off", "false", "no", "0", "disabled"):
        return "off"
    return None


def read_regular(path, limit=1 << 20):
    """Read PATH without following a symlink, or None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as fh:
            fd = None
            return fh.read(limit)
    except OSError:
        return None
    finally:
        if fd is not None:
            os.close(fd)


def current():
    # Ignore the file when it or its folder ~/.config/demiarch is a symlink.
    if os.path.islink(config_dir()):
        return DEFAULT
    raw = read_regular(config_path(), 4096)
    if raw is None:
        return DEFAULT
    first = raw.splitlines()[0] if raw.splitlines() else ""
    return normalize(first) or DEFAULT


def last_action():
    if os.path.islink(state_dir()):
        return "none"
    raw = read_regular(last_path(), 4096)
    if raw is None or not raw.strip():
        return "none"
    return raw.strip().splitlines()[0]


def check_parent(path):
    parent = os.path.dirname(path)
    if os.path.islink(parent):
        raise OSError("refusing to write through symlink %s" % parent)
    os.makedirs(parent, exist_ok=True)
    if os.path.islink(path):
        raise OSError("refusing to replace symlink %s" % path)


def atomic_write(path, text, prefix):
    check_parent(path)
    fd, tmp = tempfile.mkstemp(prefix=prefix, dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record_last(text):
    try:
        atomic_write(last_path(), text + "\n", ".caps-super-swap-last.")
    except OSError:
        pass


# ── Keymap ───────────────────────────────────────────────────────────────────────────────

class RuleNames(ctypes.Structure):
    _fields_ = [(n, ctypes.c_char_p)
                for n in ("rules", "model", "layout", "variant", "options")]


_xkb = None


def xkb():
    global _xkb
    if _xkb is None:
        lib = ctypes.CDLL("libxkbcommon.so.0")
        lib.xkb_context_new.restype = ctypes.c_void_p
        lib.xkb_context_new.argtypes = [ctypes.c_int]
        lib.xkb_keymap_new_from_names.restype = ctypes.c_void_p
        lib.xkb_keymap_new_from_names.argtypes = [ctypes.c_void_p, ctypes.POINTER(RuleNames),
                                                  ctypes.c_int]
        lib.xkb_keymap_new_from_string.restype = ctypes.c_void_p
        lib.xkb_keymap_new_from_string.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.xkb_keymap_get_as_string.restype = ctypes.c_void_p
        lib.xkb_keymap_get_as_string.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.xkb_keymap_unref.argtypes = [ctypes.c_void_p]
        lib.xkb_context_unref.argtypes = [ctypes.c_void_p]
        _xkb = lib
    return _xkb


def dump(lib, km):
    ptr = lib.xkb_keymap_get_as_string(km, 1)
    if not ptr:
        return None
    return ctypes.cast(ptr, ctypes.c_char_p).value.decode("utf-8", "replace")


def b(value):
    value = (value or "").strip()
    return value.encode("utf-8") if value else None


def compile_names(layout, variant, model, rules, options):
    lib = xkb()
    ctx = lib.xkb_context_new(0)
    try:
        names = RuleNames(b(rules), b(model), b(layout) or b"us", b(variant), b(options))
        km = lib.xkb_keymap_new_from_names(ctx, ctypes.byref(names), 0)
        if not km:
            # A bad layout or option falls back to the plain "us" keymap, as Hyprland does.
            names = RuleNames(None, None, b"us", None, None)
            km = lib.xkb_keymap_new_from_names(ctx, ctypes.byref(names), 0)
        if not km:
            return None
        try:
            return dump(lib, km)
        finally:
            lib.xkb_keymap_unref(km)
    finally:
        lib.xkb_context_unref(ctx)


def compile_text(text):
    lib = xkb()
    ctx = lib.xkb_context_new(0)
    try:
        km = lib.xkb_keymap_new_from_string(ctx, text.encode("utf-8"), 1, 0)
        if not km:
            return None
        try:
            return dump(lib, km)
        finally:
            lib.xkb_keymap_unref(km)
    finally:
        lib.xkb_context_unref(ctx)


KEY_RE = re.compile(r"^(\s*)key\s+<([A-Za-z0-9_]+)>(.*)$")
MODMAP_RE = re.compile(r"^(\s*modifier_map\s+\S+\s*\{)([^}]*)(\}.*)$")


def key_blocks(lines):
    """name -> (start, end) line indexes of its key block in the symbols section."""
    blocks = {}
    in_symbols = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("xkb_symbols"):
            in_symbols = True
        if in_symbols:
            m = KEY_RE.match(line)
            if m:
                end = i
                while end < len(lines) and "};" not in lines[end]:
                    end += 1
                blocks[m.group(2)] = (i, end)
                i = end
        i += 1
    return blocks


def swap_keys(text):
    """Exchange the Caps Lock key with the Super keys in an expanded keymap."""
    lines = text.split("\n")
    blocks = key_blocks(lines)
    if "CAPS" not in blocks or "LWIN" not in blocks:
        raise ValueError("keymap has no Caps Lock or Super key")
    supers = [k for k in ("LWIN", "RWIN") if k in blocks]

    def body(name):
        start, end = blocks[name]
        m = KEY_RE.match(lines[start])
        return [m.group(3)] + lines[start + 1:end + 1]

    caps_body = body("CAPS")
    super_body = body("LWIN")

    def rebuild(name, new_body):
        start, _ = blocks[name]
        indent = KEY_RE.match(lines[start]).group(1)
        return [indent + "key <%s>" % name + new_body[0]] + new_body[1:]

    new_blocks = {"CAPS": rebuild("CAPS", super_body)}
    for s in supers:
        new_blocks[s] = rebuild(s, caps_body)
    for name in sorted(new_blocks, key=lambda n: blocks[n][0], reverse=True):
        start, end = blocks[name]
        lines[start:end + 1] = new_blocks[name]

    # Modifier maps belong to physical keys: the Caps Lock key takes the modifiers of the
    # Super keys, and both Super keys take the modifiers of the Caps Lock key.
    for i, line in enumerate(lines):
        m = MODMAP_RE.match(line)
        if not m:
            continue
        keys = [k.strip() for k in m.group(2).split(",") if k.strip()]
        had_caps = "<CAPS>" in keys
        had_super = any("<%s>" % s in keys for s in supers)
        if not had_caps and not had_super:
            continue
        out = [k for k in keys if k != "<CAPS>" and k not in ("<%s>" % s for s in supers)]
        if had_super:
            out.append("<CAPS>")
        if had_caps:
            out.extend("<%s>" % s for s in supers)
        lines[i] = m.group(1) + " " + ", ".join(out) + " " + m.group(3)
    return "\n".join(lines)


def render(opts):
    base = None
    kb_file = opts.get("kb-file", "").strip()
    if kb_file:
        home = os.environ.get("HOME", "")
        if kb_file.startswith("~/"):
            kb_file = os.path.join(home, kb_file[2:])
        elif not os.path.isabs(kb_file):
            kb_file = os.path.join(home, ".config", "hypr", kb_file)
        raw = read_regular(kb_file, 16 << 20)
        if raw is not None:
            base = compile_text(raw)
    if base is None:
        base = compile_names(opts.get("layout"), opts.get("variant"), opts.get("model"),
                             opts.get("rules"), opts.get("options"))
    if base is None:
        raise OSError("could not compile the keyboard layout")
    swapped = swap_keys(base)
    if compile_text(swapped) is None:
        raise OSError("the swapped keymap did not compile")
    path = keymap_path()
    atomic_write(path, swapped, ".caps-super-swap.keymap.")
    return path


def cmd_set(value, dry):
    new = normalize(value)
    if new is None:
        print("caps-super-swap: invalid choice '%s' (expected: on or off)" % value,
              file=sys.stderr)
        return 1
    old = current()
    if dry:
        if old == new:
            print("dry-run: Swap Caps Lock and Super is already %s; nothing would change" % new)
        else:
            print("dry-run: would set Swap Caps Lock and Super "
                  "from %s to %s and reload Hyprland" % (old, new))
        return 0
    atomic_write(config_path(), new + "\n", ".caps-super-swap.")
    record_last("set %s" % new)
    print("Swap Caps Lock and Super: %s" % new)
    return 0


def main(argv):
    dry = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    cmd = args[0] if args else "status"
    try:
        if cmd == "status":
            print("Swap Caps Lock and Super: %s" % current())
            print("last: %s" % last_action())
            return 0
        if cmd == "get":
            print(current())
            return 0
        if cmd == "set":
            if len(args) != 2:
                print("caps-super-swap: set needs a value (on or off)", file=sys.stderr)
                return 1
            return cmd_set(args[1], dry)
        if cmd == "toggle":
            if len(args) != 1:
                print("caps-super-swap: toggle takes no arguments", file=sys.stderr)
                return 1
            return cmd_set("off" if current() == "on" else "on", dry)
        if cmd == "last":
            print(last_action())
            return 0
        if cmd == "keymap":
            print(keymap_path())
            return 0
        if cmd == "render":
            opts = {}
            rest = args[1:]
            while rest:
                a = rest.pop(0)
                if a.startswith("--") and "=" in a:
                    k, v = a[2:].split("=", 1)
                    opts[k] = v
                elif a.startswith("--") and rest:
                    opts[a[2:]] = rest.pop(0)
                else:
                    print("caps-super-swap: bad render argument '%s'" % a, file=sys.stderr)
                    return 1
            print(render(opts))
            return 0
        if cmd in ("-h", "--help"):
            print(__doc__.strip())
            return 0
    except (OSError, ValueError) as err:
        print("caps-super-swap: %s" % err, file=sys.stderr)
        return 1
    print("usage: caps-super-swap.py [status | get | set on|off [--dry-run] | "
          "toggle [--dry-run] | last | render ... | keymap]", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
