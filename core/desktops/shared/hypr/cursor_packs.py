"""Custom demiarch-cursor packs (#519).

Packs live in ~/.config/demiarch/cursors/<pack-name>/ as PNG images named by state,
with an optional cursor.json. The selected pack is the plugin:demiarch_cursor:pack
override in ~/.config/demiarch/hyprland-settings.json, the same store Cursor settings
uses. Archive and folder imports go through the checks in cursor-settings.py.

Commands are exposed as `cursor.sh pack ...`; see docs/cursor-packs.md.
"""
import datetime
import json
import os
import re
import shutil
import stat
import struct
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

PACK_KEY = "plugin:demiarch_cursor:pack"
BUILTIN = "builtin"
PACK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
IMAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,123}\.png$")
MIN_SIDE = 8
MAX_SIDE = 512
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024

# (canonical state, file name, alternate file name or None)
STATES = [
    ("default", "default.png", None),
    ("pointer", "pointer.png", None),
    ("text", "text.png", None),
    ("resize-ns", "resize-ns.png", "ns-resize.png"),
    ("resize-ew", "resize-ew.png", "ew-resize.png"),
    ("resize-nwse", "resize-nwse.png", "nwse-resize.png"),
    ("resize-nesw", "resize-nesw.png", "nesw-resize.png"),
    ("move", "move.png", None),
    ("grab", "grab.png", None),
    ("grabbing", "grabbing.png", None),
    ("crosshair", "crosshair.png", None),
    ("not-allowed", "not-allowed.png", None),
    ("wait", "wait.png", None),
]
STATE_KEYS = {s[0] for s in STATES} | {s[2][:-4] for s in STATES if s[2]}
COLOR_MODES = {"auto": "auto", "mask": "mask", "mono": "mask", "theme": "mask",
               "color": "color", "full": "color", "original": "color"}
MANIFEST_KEYS = {"name", "color_mode", "hotspot", "scale", "states"}
STATE_ENTRY_KEYS = {"image", "color_mode", "hotspot", "scale"}


class PackError(Exception):
    pass


def _cs():
    import importlib.machinery
    import importlib.util

    existing = sys.modules.get("cursor_settings_packs")
    if existing is not None:
        return existing
    loader = importlib.machinery.SourceFileLoader(
        "cursor_settings_packs", os.path.join(HERE, "cursor-settings.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cursor_settings_packs"] = mod
    loader.exec_module(mod)
    return mod


def _store():
    return _cs().store


def _register_store_key():
    """Make the pack selection a plugin string option of the shared settings store."""
    store = _store()
    if PACK_KEY in store.BY_KEY:
        return store
    opt = {
        "key": PACK_KEY,
        "category": "cursor",
        "subsection": "demiarch-cursor",
        "label": "Cursor Pack",
        "type": "string",
        "default": "",
        "description": "Custom demiarch-cursor pack in ~/.config/demiarch/cursors (empty uses the built-in shapes).",
        "plugin": True,
    }
    store.BY_KEY[PACK_KEY] = opt
    store.PLUGIN_OPTIONS.append(opt)
    store.GUI_OPTIONS.append(opt)
    return store


# ─────────────────────────────────────────────────────────────────────── paths ──
def packs_dir(environ=None):
    return os.path.join(_cs().config_home(environ), "demiarch", "cursors")


def log_path(environ=None):
    env = os.environ if environ is None else environ
    state = env.get("XDG_STATE_HOME") or os.path.join(_cs().home_dir(env), ".local", "state")
    return os.path.join(state, "demiarch", "cursor-packs.log")


def valid_name(name):
    return bool(PACK_NAME_RE.match(name or "")) and name != BUILTIN


def _is_link(path):
    return _cs()._is_link(path)


# ────────────────────────────────────────────────────────────────── validation ──
def _png_info(path):
    """Return (width, height, color_type) from a PNG header, or raise PackError."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise PackError("missing")
    if stat.S_ISLNK(st.st_mode):
        raise PackError("is a symlink")
    if not stat.S_ISREG(st.st_mode):
        raise PackError("is not a regular file")
    if st.st_size > MAX_IMAGE_BYTES:
        raise PackError("is larger than 8 MB")
    with open(path, "rb") as fh:
        head = fh.read(33)
        rest = fh.read()
    if len(head) < 33 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise PackError("is not a PNG image")
    width, height, _depth, color_type = struct.unpack(">IIBB", head[16:26])
    if not (MIN_SIDE <= width <= MAX_SIDE and MIN_SIDE <= height <= MAX_SIDE):
        raise PackError(f"is {width}x{height}; each side must be {MIN_SIDE}-{MAX_SIDE} pixels")
    # Walk chunks to confirm the file is complete and its CRCs match.
    data = head[8:] + rest
    pos = 0
    seen_idat = False
    seen_iend = False
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        end = pos + 8 + length
        if end + 4 > len(data):
            raise PackError("is a truncated PNG")
        crc = struct.unpack(">I", data[end:end + 4])[0]
        if zlib.crc32(data[pos + 4:end]) & 0xFFFFFFFF != crc:
            raise PackError("has a corrupt PNG chunk")
        if ctype == b"IDAT":
            seen_idat = True
        if ctype == b"IEND":
            seen_iend = True
            break
        pos = end + 4
    if not seen_idat or not seen_iend:
        raise PackError("is an incomplete PNG")
    return width, height, color_type


def _check_hotspot(value, where, errors):
    if isinstance(value, list):
        if len(value) != 2 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            errors.append(f"{where}: hotspot must be [x, y]")
            return
        if not all(0 <= v <= 1 for v in value):
            errors.append(f"{where}: hotspot [x, y] is normalized and must be within 0-1")
        return
    if isinstance(value, dict):
        if set(value) - {"x", "y", "unit"}:
            errors.append(f"{where}: hotspot object only takes x, y and unit")
        x, y = value.get("x"), value.get("y")
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (x, y)):
            errors.append(f"{where}: hotspot x and y must be numbers")
            return
        unit = value.get("unit", "normalized")
        if unit not in ("normalized", "px"):
            errors.append(f"{where}: hotspot unit must be normalized or px")
        elif unit == "normalized" and not (0 <= x <= 1 and 0 <= y <= 1):
            errors.append(f"{where}: normalized hotspot must be within 0-1")
        elif unit == "px" and (x < 0 or y < 0 or x > MAX_SIDE or y > MAX_SIDE):
            errors.append(f"{where}: pixel hotspot is outside the image")
        return
    errors.append(f"{where}: hotspot must be [x, y] or an object with x, y and unit")


def _check_scale(value, where, errors):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.25 <= value <= 2:
        errors.append(f"{where}: scale must be a number from 0.25 to 2")


def _check_mode(value, where, errors):
    if not isinstance(value, str) or value not in COLOR_MODES:
        errors.append(f"{where}: color_mode must be auto, mask, or color")


def validate_pack_dir(path):
    """Validate an unpacked pack folder. Returns a report dict."""
    report = {"path": path, "valid": False, "states": {}, "fallback": [], "errors": [], "warnings": []}
    errors = report["errors"]
    warnings = report["warnings"]
    if _is_link(path):
        errors.append("pack folder is a symlink")
        return report
    if not os.path.isdir(path):
        errors.append("not a folder")
        return report

    manifest = {}
    mpath = os.path.join(path, "cursor.json")
    if os.path.lexists(mpath):
        if _is_link(mpath):
            errors.append("cursor.json is a symlink")
        elif not os.path.isfile(mpath):
            errors.append("cursor.json is not a regular file")
        elif os.path.getsize(mpath) > MAX_MANIFEST_BYTES:
            errors.append("cursor.json is larger than 64 KB")
        else:
            try:
                with open(mpath, "r", encoding="utf-8") as fh:
                    manifest = json.load(fh)
                if not isinstance(manifest, dict):
                    errors.append("cursor.json must be a JSON object")
                    manifest = {}
            except (ValueError, UnicodeDecodeError) as exc:
                errors.append(f"cursor.json is not valid JSON ({exc})")
                manifest = {}
    for key in sorted(set(manifest) - MANIFEST_KEYS):
        warnings.append(f"cursor.json: unknown key {key!r} is ignored")
    if "name" in manifest and not isinstance(manifest["name"], str):
        errors.append("cursor.json: name must be a string")
    if "color_mode" in manifest:
        _check_mode(manifest["color_mode"], "cursor.json", errors)
    if "hotspot" in manifest:
        _check_hotspot(manifest["hotspot"], "cursor.json", errors)
    if "scale" in manifest:
        _check_scale(manifest["scale"], "cursor.json", errors)
    states = manifest.get("states", {})
    if not isinstance(states, dict):
        errors.append("cursor.json: states must be an object")
        states = {}

    known_files = set()
    for state, fname, alt in STATES:
        entry = states.get(state)
        if entry is None and alt:
            entry = states.get(alt[:-4])
        image = None
        if isinstance(entry, str):
            image = entry
        elif isinstance(entry, dict):
            for key in sorted(set(entry) - STATE_ENTRY_KEYS):
                warnings.append(f"states.{state}: unknown key {key!r} is ignored")
            image = entry.get("image")
            if image is not None and not isinstance(image, str):
                errors.append(f"states.{state}: image must be a file name")
                image = None
            if "color_mode" in entry:
                _check_mode(entry["color_mode"], f"states.{state}", errors)
            if "hotspot" in entry:
                _check_hotspot(entry["hotspot"], f"states.{state}", errors)
            if "scale" in entry:
                _check_scale(entry["scale"], f"states.{state}", errors)
        elif entry is not None:
            errors.append(f"states.{state}: must be a file name or an object")
        if image is not None:
            if not IMAGE_NAME_RE.match(image):
                errors.append(f"states.{state}: image must be a .png file name inside the pack")
                continue
        else:
            image = fname
            if not os.path.lexists(os.path.join(path, image)) and alt and os.path.lexists(os.path.join(path, alt)):
                image = alt
        known_files.add(image)
        ipath = os.path.join(path, image)
        if not os.path.lexists(ipath):
            if isinstance(entry, (str, dict)):
                errors.append(f"states.{state}: {image} is missing")
            else:
                report["fallback"].append(state)
            continue
        try:
            w, h, _ct = _png_info(ipath)
        except PackError as exc:
            errors.append(f"{state}: {image} {exc}")
            continue
        report["states"][state] = {"image": image, "width": w, "height": h}

    for key in sorted(set(states) - STATE_KEYS):
        warnings.append(f"cursor.json: unknown state {key!r} is ignored")
    try:
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            if os.path.islink(full):
                errors.append(f"{name} is a symlink")
            elif name.endswith(".png") and name not in known_files:
                warnings.append(f"{name} does not name a cursor state and is ignored")
    except OSError as exc:
        errors.append(str(exc))

    if not report["states"] and not errors:
        errors.append("pack has no usable cursor images")
    report["name"] = manifest.get("name") if isinstance(manifest.get("name"), str) else None
    report["valid"] = not errors
    return report


# ─────────────────────────────────────────────────────────────────── discovery ──
def list_packs(environ=None):
    root = packs_dir(environ)
    packs = []
    if _is_link(root) or not os.path.isdir(root):
        return packs
    for name in sorted(os.listdir(root), key=str.lower):
        if name.startswith(".") or not valid_name(name):
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path) and not os.path.islink(path):
            continue
        report = validate_pack_dir(path)
        packs.append({
            "name": name,
            "path": path,
            "valid": report["valid"],
            "states": sorted(report["states"]),
            "fallback": report["fallback"],
            "errors": report["errors"],
            "warnings": report["warnings"],
            "title": report.get("name"),
        })
    return packs


def active_pack(environ=None):
    store = _register_store_key()
    value = store.read_settings([PACK_KEY], environ)[PACK_KEY]["value"] or ""
    value = str(value).strip()
    return BUILTIN if value in ("", BUILTIN) else value


def read_log(environ=None):
    path = log_path(environ)
    try:
        if _is_link(path):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            lines = [line.rstrip("\n") for line in fh if line.strip()]
    except (FileNotFoundError, UnicodeDecodeError):
        return None
    if not lines:
        return None
    try:
        return json.loads(lines[-1])
    except ValueError:
        return {"action": "unknown", "detail": lines[-1]}


def write_log(action, detail, result, environ=None):
    path = log_path(environ)
    directory = os.path.dirname(path)
    if _is_link(directory) or _is_link(path):
        return
    os.makedirs(directory, exist_ok=True)
    lines = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = [line for line in fh if line.strip()]
    except (FileNotFoundError, UnicodeDecodeError):
        lines = []
    entry = {
        "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "action": action,
        "detail": detail,
        "result": result,
    }
    lines.append(json.dumps(entry, sort_keys=True) + "\n")
    lines = lines[-20:]
    fd, tmp = tempfile.mkstemp(prefix=".cursor-packs.", dir=directory)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.writelines(lines)
    os.replace(tmp, path)


def status(environ=None):
    packs = list_packs(environ)
    active = active_pack(environ)
    installed = {p["name"] for p in packs}
    return {
        "active": active,
        "active_installed": active == BUILTIN or active in installed,
        "packs_dir": packs_dir(environ),
        "packs": packs,
        "installed": len(packs),
        "valid": sum(1 for p in packs if p["valid"]),
        "invalid": sum(1 for p in packs if not p["valid"]),
        "store": _store().json_overrides_path(environ),
        "log": log_path(environ),
        "last_action": read_log(environ),
    }


# ───────────────────────────────────────────────────────────────────── actions ──
def _find_pack_roots(stage):
    """A pack is the staging root, or a folder inside it holding cursor.json or state PNGs."""
    names = {s[1] for s in STATES} | {s[2] for s in STATES if s[2]} | {"cursor.json"}

    def looks_like_pack(path):
        try:
            return any(n in names for n in os.listdir(path))
        except OSError:
            return False

    if looks_like_pack(stage):
        return [stage]
    roots = []

    def walk(path, depth):
        if depth > 4:
            return
        try:
            entries = sorted(os.listdir(path))
        except OSError:
            return
        for name in entries:
            child = os.path.join(path, name)
            if name.startswith(".") or name == "__MACOSX" or os.path.islink(child) or not os.path.isdir(child):
                continue
            if looks_like_pack(child):
                roots.append(child)
            else:
                walk(child, depth + 1)

    walk(stage, 0)
    return roots


def _check_packs_parent(environ=None, create=True):
    cs = _cs()
    root = packs_dir(environ)
    # Refuse symlinked ~/.config, ~/.config/demiarch or packs folder.
    probe = root
    home = os.path.normpath(cs.home_dir(environ))
    while True:
        if cs._is_link(probe):
            raise PackError(f"refusing symlinked folder: {probe}")
        if os.path.normpath(probe) in (home, "/"):
            break
        nxt = os.path.dirname(probe)
        if nxt == probe:
            break
        probe = nxt
    if os.path.lexists(root) and not os.path.isdir(root):
        raise PackError(f"not a folder: {root}")
    if create:
        os.makedirs(root, exist_ok=True)
    return root


def install_pack(source, name=None, dry_run=False, replace=False, environ=None):
    cs = _cs()
    source = os.path.abspath(os.path.expanduser(source))
    if not os.path.lexists(source):
        raise PackError(f"no such file or folder: {source}")
    root = _check_packs_parent(environ, create=not dry_run)
    stage_parent = root if (not dry_run and os.path.isdir(root)) else None
    stage = tempfile.mkdtemp(prefix=".cursor-pack-import.", dir=stage_parent)
    try:
        budget = cs._Budget()
        try:
            cs._stage_source(source, stage, budget)
        except cs.CursorError as exc:
            raise PackError(str(exc)) from exc
        roots = _find_pack_roots(stage)
        if not roots:
            raise PackError("no cursor pack found (need PNG images named by state, or cursor.json)")
        if len(roots) > 1:
            raise PackError("source contains more than one pack; install each pack folder separately")
        pack_root = roots[0]
        try:
            cs._verify_links(pack_root)
        except cs.CursorError as exc:
            raise PackError(str(exc)) from exc
        if name is None:
            if pack_root != stage:
                name = os.path.basename(pack_root)
            else:
                name = cs._name_from_source(source)
        name = str(name).strip()
        if not valid_name(name):
            raise PackError(f"invalid pack name: {name!r} (letters, digits, '.', '_' and '-', not 'builtin')")
        report = validate_pack_dir(pack_root)
        if not report["valid"]:
            raise PackError("invalid pack: " + "; ".join(report["errors"]))
        dest = os.path.join(root, name)
        exists = os.path.lexists(dest)
        if exists and os.path.islink(dest):
            raise PackError(f"refusing to replace a symlink: {dest}")
        if exists and not replace:
            raise PackError(f"pack already installed: {name} (use --replace)")
        result = {
            "name": name,
            "path": dest,
            "states": sorted(report["states"]),
            "fallback": report["fallback"],
            "warnings": report["warnings"],
            "replaced": exists,
            "dry_run": dry_run,
        }
        if dry_run:
            return result
        hold = None
        backup = None
        if exists:
            hold = tempfile.mkdtemp(prefix=".cursor-pack-old.", dir=root)
            backup = os.path.join(hold, name)
            os.rename(dest, backup)
        try:
            os.rename(pack_root, dest)
        except BaseException:
            if backup:
                os.rename(backup, dest)
            raise
        finally:
            if hold:
                shutil.rmtree(hold, ignore_errors=True)
        os.chmod(dest, 0o755)
        write_log("install", name, "replaced" if exists else "installed", environ)
        return result
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _resolve_validate_target(target, environ=None):
    if target is None:
        return None
    if os.path.lexists(os.path.expanduser(target)) and (os.sep in target or target.startswith(".") or not valid_name(target) or not os.path.isdir(os.path.join(packs_dir(environ), target))):
        return os.path.abspath(os.path.expanduser(target))
    if not valid_name(target):
        raise PackError(f"invalid pack name: {target!r}")
    path = os.path.join(packs_dir(environ), target)
    if not os.path.lexists(path):
        raise PackError(f"pack not installed: {target}")
    return path


def validate(target=None, environ=None):
    path = _resolve_validate_target(target, environ)
    if path is None:
        reports = []
        for pack in list_packs(environ):
            rep = validate_pack_dir(pack["path"])
            rep["pack"] = pack["name"]
            reports.append(rep)
        return reports
    if os.path.isfile(path) and not os.path.islink(path):
        # Validate an archive without installing it.
        cs = _cs()
        stage = tempfile.mkdtemp(prefix=".cursor-pack-check.")
        try:
            try:
                cs._stage_source(path, stage, cs._Budget())
            except cs.CursorError as exc:
                raise PackError(str(exc)) from exc
            roots = _find_pack_roots(stage)
            if len(roots) != 1:
                raise PackError("archive does not contain exactly one cursor pack")
            try:
                cs._verify_links(roots[0])
            except cs.CursorError as exc:
                raise PackError(str(exc)) from exc
            rep = validate_pack_dir(roots[0])
            rep["path"] = path
            return [rep]
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    rep = validate_pack_dir(path)
    rep["pack"] = os.path.basename(os.path.normpath(path))
    return [rep]


def select_pack(name, dry_run=False, environ=None):
    store = _register_store_key()
    name = str(name).strip()
    if name in (BUILTIN, "none", "default-shapes"):
        if dry_run:
            return {"active": BUILTIN, "dry_run": True, "reloaded": False}
        _removed, reloaded = store.reset_setting(PACK_KEY, environ)
        write_log("select", BUILTIN, "ok", environ)
        return {"active": BUILTIN, "dry_run": False, "reloaded": reloaded}
    if not valid_name(name):
        raise PackError(f"invalid pack name: {name!r}")
    path = os.path.join(packs_dir(environ), name)
    if not os.path.lexists(path):
        raise PackError(f"pack not installed: {name}")
    report = validate_pack_dir(path)
    if not report["valid"]:
        raise PackError(f"pack {name} is invalid: " + "; ".join(report["errors"]))
    if dry_run:
        return {"active": name, "dry_run": True, "reloaded": False}
    try:
        _norm, reloaded = store.set_setting(PACK_KEY, name, environ)
    except ValueError as exc:
        raise PackError(str(exc)) from exc
    write_log("select", name, "ok", environ)
    return {"active": name, "dry_run": False, "reloaded": reloaded}


def remove_pack(name, dry_run=False, environ=None):
    cs = _cs()
    name = str(name).strip()
    if not valid_name(name):
        raise PackError(f"invalid pack name: {name!r}")
    root = packs_dir(environ)
    try:
        cs._check_no_symlink_parents(root, environ)
    except cs.CursorError as exc:
        raise PackError(str(exc)) from exc
    path = os.path.join(root, name)
    if not os.path.lexists(path):
        raise PackError(f"pack not installed: {name}")
    if os.path.islink(path):
        raise PackError(f"refusing to remove through a symlink: {path}")
    if not os.path.isdir(path):
        raise PackError(f"not a pack folder: {path}")
    was_active = active_pack(environ) == name
    if dry_run:
        return {"name": name, "path": path, "was_active": was_active, "dry_run": True}
    shutil.rmtree(path)
    reloaded = False
    if was_active:
        _removed, reloaded = _register_store_key().reset_setting(PACK_KEY, environ)
    write_log("remove", name, "removed; switched to builtin" if was_active else "removed", environ)
    return {"name": name, "path": path, "was_active": was_active, "dry_run": False, "reloaded": reloaded}


# ───────────────────────────────────────────────────────────────────────── CLI ──
USAGE = """cursor.sh pack - custom demiarch-cursor packs (#519)

  cursor.sh pack status [--json]                 active pack, installed packs, paths, last action
  cursor.sh pack list [--json]                   installed packs
  cursor.sh pack validate [NAME|PATH] [--json]   check an installed pack, a folder, or an archive
  cursor.sh pack install PATH [--name NAME] [--replace] [--dry-run] [--json]
  cursor.sh pack select NAME|builtin [--dry-run] [--json]
  cursor.sh pack remove NAME [--dry-run] [--json]
  cursor.sh pack log [--json]                    last pack action
"""


def _split_flags(args):
    flags = {"json": False, "dry_run": False, "replace": False, "name": None}
    rest = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--json":
            flags["json"] = True
        elif a == "--dry-run":
            flags["dry_run"] = True
        elif a == "--replace":
            flags["replace"] = True
        elif a == "--name":
            if i + 1 >= len(args):
                raise PackError("--name needs a value")
            flags["name"] = args[i + 1]
            i += 1
        elif a.startswith("--name="):
            flags["name"] = a.split("=", 1)[1]
        else:
            rest.append(a)
        i += 1
    return flags, rest


def _emit(obj, as_json, text_lines):
    if as_json:
        print(json.dumps(obj, indent=2, sort_keys=True))
    else:
        for line in text_lines:
            print(line)


def _last_line(entry):
    if not entry:
        return "last: none"
    return f"last: {entry.get('time', '')} {entry.get('action', '')} {entry.get('detail', '')} {entry.get('result', '')}".rstrip()


def main(argv):
    args = list(argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(USAGE.strip())
        return 0
    cmd = args[0]
    try:
        flags, rest = _split_flags(args[1:])
        as_json = flags["json"]
        if cmd == "status" and not rest:
            st = status()
            lines = [
                f"active: {st['active']}" + ("" if st["active_installed"] else " (not installed; built-in shapes)"),
                f"packs: {st['installed']} installed, {st['valid']} valid, {st['invalid']} invalid",
                f"packs-dir: {st['packs_dir']}",
                f"store: {st['store']}",
            ]
            for p in st["packs"]:
                mark = "*" if p["name"] == st["active"] else " "
                state = "valid" if p["valid"] else "invalid"
                lines.append(f"{mark} {p['name']}\t{state}\t{len(p['states'])} states")
            lines.append(_last_line(st["last_action"]))
            _emit(st, as_json, lines)
            return 0
        if cmd == "list" and not rest:
            packs = list_packs()
            active = active_pack()
            for p in packs:
                p["active"] = p["name"] == active
            lines = []
            for p in packs:
                mark = "*" if p["active"] else " "
                lines.append(f"{mark} {p['name']}\t{'valid' if p['valid'] else 'invalid'}\t{','.join(p['states']) or '-'}")
            if not packs:
                lines.append("no packs installed")
            _emit(packs, as_json, lines)
            return 0
        if cmd == "validate" and len(rest) <= 1:
            reports = validate(rest[0] if rest else None)
            lines = []
            ok = True
            for rep in reports:
                label = rep.get("pack") or rep["path"]
                if rep["valid"]:
                    lines.append(f"valid {label}: {len(rep['states'])} states, {len(rep['fallback'])} built-in fallbacks")
                else:
                    ok = False
                    lines.append(f"invalid {label}: " + "; ".join(rep["errors"]))
                for w in rep["warnings"]:
                    lines.append(f"  warning: {w}")
            if not reports:
                lines.append("no packs installed")
            _emit(reports, as_json, lines)
            return 0 if ok else 1
        if cmd in ("install", "import") and len(rest) == 1:
            res = install_pack(rest[0], flags["name"], flags["dry_run"], flags["replace"])
            verb = "would install" if res["dry_run"] else ("replaced" if res["replaced"] else "installed")
            lines = [f"{verb} {res['name']} ({len(res['states'])} states, {len(res['fallback'])} built-in fallbacks)"]
            lines += [f"  warning: {w}" for w in res["warnings"]]
            _emit(res, as_json, lines)
            return 0
        if cmd in ("select", "use") and len(rest) == 1:
            res = select_pack(rest[0], flags["dry_run"])
            verb = "would select" if res["dry_run"] else "selected"
            _emit(res, as_json, [f"{verb} {res['active']}" + (" (Hyprland reloaded)" if res["reloaded"] else "")])
            return 0
        if cmd in ("remove", "uninstall") and len(rest) == 1:
            res = remove_pack(rest[0], flags["dry_run"])
            verb = "would remove" if res["dry_run"] else "removed"
            extra = " (was active; built-in shapes restored)" if res["was_active"] else ""
            _emit(res, as_json, [f"{verb} {res['name']}{extra}"])
            return 0
        if cmd == "log" and not rest:
            entry = read_log()
            _emit(entry or {}, as_json, [_last_line(entry)])
            return 0
    except (PackError, OSError) as err:
        if "--json" in args:
            print(json.dumps({"error": str(err)}, sort_keys=True))
        print(f"cursor-packs: {err}", file=sys.stderr)
        return 1
    print(USAGE.strip(), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
