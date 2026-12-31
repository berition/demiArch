#!/usr/bin/env python3
"""Cursor settings (#516): configure demiarch-cursor, switch cursor themes, import themes.

  cursor-settings.py                       open the GTK3 Cursor settings window
  cursor-settings.py status [--json]       demiarch-cursor settings and the chosen theme
  cursor-settings.py list [--json]         installed Xcursor and Hyprcursor themes
  cursor-settings.py set theme NAME        use cursor theme NAME
  cursor-settings.py set theme-size N      cursor theme size in pixels
  cursor-settings.py set enabled on|off    turn demiarch-cursor on or off
  cursor-settings.py set size N            demiarch-cursor size (0 follows the cursor size)
  cursor-settings.py set morph MS          demiarch-cursor morph duration in milliseconds
  cursor-settings.py set morph-style STYLE demiarch-cursor morph style: parametric or blend
  cursor-settings.py reset SETTING         back to the default (enabled, size, morph, morph-style,
                                           theme, theme-size, or all)
  cursor-settings.py install PATH [--json] install cursor themes from an archive or folder
  cursor-settings.py remove NAME           remove a user-installed cursor theme
  cursor-settings.py apply                 re-apply the saved theme to GTK, gsettings and Qt
  cursor-settings.py pack ...              custom demiarch-cursor packs (cursor-settings.py pack --help)

demiarch-cursor on/off, its size, morph duration and morph style, and the chosen theme and theme size are
overrides in ~/.config/demiarch/hyprland-settings.json, the same store Settings -> Advanced
uses. hyprland-settings.py writes ~/.config/demiarch/hyprland-settings.lua from it, and
user-settings.lua loads that file after plugins.lua and visuals.lua.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)

ENABLED_KEY = "plugin:demiarch_cursor:enabled"
SIZE_KEY = "plugin:demiarch_cursor:size"
MORPH_KEY = "plugin:demiarch_cursor:morph_ms"
MORPH_STYLE_KEY = "plugin:demiarch_cursor:morph_style"
MORPH_STYLES = ("parametric", "blend")
DEFAULT_MORPH_STYLE = "parametric"
DEFAULT_THEME = "Adwaita"
# The generated demiarch Xcursor theme (#517), used by apps while demiarch-cursor is on
# and no other cursor theme was chosen.
GENERATED_THEME = "demiarch"
DEFAULT_THEME_SIZE = 24

SETTING_KEYS = {
    "enabled": ENABLED_KEY,
    "size": SIZE_KEY,
    "morph": MORPH_KEY,
    "morph-style": MORPH_STYLE_KEY,
}
# Alternate spellings accepted on the command line.
SETTING_ALIASES = {
    "morph_style": "morph-style",
}

MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_MEMBERS = 5000
MAX_DEPTH = 12
MAX_THEME_DEPTH = 4
CHUNK = 64 * 1024

ARCHIVE_SUFFIXES = (
    ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz2", ".tbz",
    ".tar.zst", ".tzst", ".tar", ".zip",
)
THEME_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+ -]{0,127}$")


class CursorError(Exception):
    pass


def load_store():
    import importlib.machinery
    import importlib.util

    existing = sys.modules.get("hyprland_settings_store")
    if existing is not None:
        return existing
    path = os.path.join(HERE, "hyprland-settings.py")
    loader = importlib.machinery.SourceFileLoader("hyprland_settings_store", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hyprland_settings_store"] = mod
    loader.exec_module(mod)
    return mod


store = load_store()
THEME_KEY = store.CURSOR_THEME_KEY
THEME_SIZE_KEY = store.CURSOR_THEME_SIZE_KEY
SETTING_KEYS["theme"] = THEME_KEY
SETTING_KEYS["theme-size"] = THEME_SIZE_KEY


# ─────────────────────────────────────────────────────────────────────── paths ──
def home_dir(environ=None):
    env = os.environ if environ is None else environ
    return env.get("HOME") or os.path.expanduser("~")


def config_home(environ=None):
    env = os.environ if environ is None else environ
    return env.get("XDG_CONFIG_HOME") or os.path.join(home_dir(env), ".config")


def data_home(environ=None):
    env = os.environ if environ is None else environ
    return env.get("XDG_DATA_HOME") or os.path.join(home_dir(env), ".local", "share")


def user_icon_dirs(environ=None):
    return [
        os.path.join(data_home(environ), "icons"),
        os.path.join(home_dir(environ), ".icons"),
    ]


def system_icon_dirs(environ=None):
    env = os.environ if environ is None else environ
    override = env.get("DEMIARCH_SYSTEM_ICON_DIRS")
    if override:
        return [p for p in override.split(os.pathsep) if p]
    dirs = []
    for base in (env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"):
        if base:
            dirs.append(os.path.join(base, "icons"))
    dirs.append("/usr/share/pixmaps")
    return dirs


def install_dir(environ=None):
    return os.path.join(data_home(environ), "icons")


def _is_link(path):
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False


# ─────────────────────────────────────────────────────────────────── discovery ──
def theme_kinds(path):
    """Return the cursor kinds a theme directory holds: "xcursor" and/or "hyprcursor"."""
    kinds = []
    try:
        if os.path.isdir(os.path.join(path, "cursors")) and os.path.isfile(
            os.path.join(path, "index.theme")
        ):
            kinds.append("xcursor")
        if os.path.isdir(os.path.join(path, "hyprcursors")) and os.path.isfile(
            os.path.join(path, "manifest.hl")
        ):
            kinds.append("hyprcursor")
    except OSError:
        pass
    return kinds


def discover_themes(environ=None):
    """Installed cursor themes, user folders first. One entry per theme name."""
    found = {}
    roots = [(d, "user") for d in user_icon_dirs(environ)]
    roots += [(d, "system") for d in system_icon_dirs(environ)]
    for root, scope in roots:
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            if name.startswith(".") or not THEME_NAME_RE.match(name):
                continue
            path = os.path.join(root, name)
            if not os.path.isdir(path):
                continue
            kinds = theme_kinds(path)
            if not kinds:
                continue
            if name in found:
                found[name]["locations"].append(path)
                for kind in kinds:
                    if kind not in found[name]["kinds"]:
                        found[name]["kinds"].append(kind)
                continue
            found[name] = {
                "name": name,
                "path": path,
                "scope": scope,
                "kinds": kinds,
                "locations": [path],
                "removable": scope == "user",
            }
    return [found[n] for n in sorted(found, key=str.lower)]


def find_theme(name, environ=None):
    for theme in discover_themes(environ):
        if theme["name"] == name:
            return theme
    return None


# ───────────────────────────────────────────────────────────── settings store ──
def read_state(environ=None):
    values = store.read_settings(
        [ENABLED_KEY, SIZE_KEY, MORPH_KEY, MORPH_STYLE_KEY, THEME_KEY, THEME_SIZE_KEY], environ
    )
    enabled = bool(values[ENABLED_KEY]["value"])
    chosen = bool(values[THEME_KEY]["modified"])
    theme = values[THEME_KEY]["value"] or DEFAULT_THEME
    # #517: while demiarch-cursor is on and no theme was chosen, apps use the generated
    # demiarch theme when it is installed. A chosen theme wins, and turning
    # demiarch-cursor off falls back to the chosen theme or Adwaita.
    if not chosen and enabled and find_theme(GENERATED_THEME, environ) is not None:
        theme = GENERATED_THEME
    return {
        "enabled": enabled,
        "theme_chosen": chosen,
        "size": int(values[SIZE_KEY]["value"]),
        "morph_ms": int(values[MORPH_KEY]["value"]),
        "morph_style": _morph_style_or_default(values[MORPH_STYLE_KEY]["value"]),
        "theme": theme,
        "theme_size": int(values[THEME_SIZE_KEY]["value"]),
        "modified": {name: values[key]["modified"] for name, key in SETTING_KEYS.items()},
        "overrides_json": store.json_overrides_path(environ),
        "overrides_lua": store.lua_overrides_path(environ),
    }


def _parse_bool(text):
    low = str(text).strip().lower()
    if low in ("on", "true", "1", "yes", "enabled"):
        return True
    if low in ("off", "false", "0", "no", "disabled"):
        return False
    raise CursorError(f"expected on or off, got {text!r}")


def _morph_style_or_default(value):
    text = str(value).strip().lower()
    return text if text in MORPH_STYLES else DEFAULT_MORPH_STYLE


def canonical_setting(setting):
    return SETTING_ALIASES.get(setting, setting)


def set_value(setting, value, environ=None):
    """Save one cursor setting in the Advanced store, reload, and re-apply the theme."""
    setting = canonical_setting(setting)
    if setting not in SETTING_KEYS:
        raise CursorError(f"unknown setting: {setting}")
    key = SETTING_KEYS[setting]
    if setting == "enabled":
        value = _parse_bool(value)
    if setting == "size":
        try:
            number = int(str(value).strip(), 10)
        except ValueError as exc:
            raise CursorError(f"size: expected an integer, got {value!r}") from exc
        if number != 0 and not 12 <= number <= 128:
            raise CursorError("size: expected 0 (follow the cursor size) or 12-128")
        value = number
    if setting == "morph-style":
        value = str(value).strip().lower()
        if value not in MORPH_STYLES:
            raise CursorError(f"morph-style: expected parametric or blend, got {value!r}")
    if setting == "theme":
        value = str(value).strip()
        if find_theme(value, environ) is None:
            raise CursorError(f"cursor theme not installed: {value}")
    try:
        norm, reloaded = store.set_setting(key, value, environ)
    except ValueError as exc:
        raise CursorError(str(exc)) from exc
    applied = apply_theme(environ)
    return norm, reloaded, applied


def reset_value(setting, environ=None):
    setting = canonical_setting(setting)
    names = list(SETTING_KEYS) if setting == "all" else [setting]
    for name in names:
        if name not in SETTING_KEYS:
            raise CursorError(f"unknown setting: {setting}")
    removed = False
    reloaded = False
    for name in names:
        try:
            did, did_reload = store.reset_setting(SETTING_KEYS[name], environ)
        except ValueError as exc:
            raise CursorError(str(exc)) from exc
        removed = removed or did
        reloaded = reloaded or did_reload
    apply_theme(environ)
    return removed, reloaded


# ───────────────────────────────────────────────────────────────── live apply ──
def _run(cmd, environ=None):
    env = os.environ if environ is None else environ
    if shutil.which(cmd[0], path=env.get("PATH")) is None:
        return False
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0


def _atomic_write_text(path, text, mode=0o644):
    directory = os.path.dirname(path)
    if _is_link(directory):
        raise CursorError(f"refusing to write through symlink: {directory}")
    os.makedirs(directory, exist_ok=True)
    if _is_link(path):
        raise CursorError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(prefix=".cursor-settings.", dir=directory)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_text(path):
    try:
        if _is_link(path):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except (FileNotFoundError, UnicodeDecodeError):
        return "" if not os.path.exists(path) else None


def _set_ini_keys(path, keys, section="Settings", drop=()):
    """Set KEY=VALUE pairs in an ini-style file, keeping every other line.

    Keys named in drop are removed from that section (stale keys from earlier builds).
    """
    text = _read_text(path)
    if text is None:
        raise CursorError(f"refusing to write through symlink or unreadable file: {path}")
    lines = text.splitlines()
    out = []
    in_section = False
    seen_section = False
    pending = dict(keys)
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_section and pending:
                out.extend(f"{k}={v}" for k, v in pending.items())
                pending = {}
            in_section = stripped[1:-1].strip() == section
            seen_section = seen_section or in_section
            out.append(line)
            continue
        if in_section and "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key in drop:
                continue
            if key in keys:
                if key in pending:
                    out.append(f"{key}={pending.pop(key)}")
                continue
        out.append(line)
    if in_section and pending:
        out.extend(f"{k}={v}" for k, v in pending.items())
        pending = {}
    if not seen_section:
        if out and out[-1].strip():
            out.append("")
        out.append(f"[{section}]")
        out.extend(f"{k}={v}" for k, v in pending.items())
    _atomic_write_text(path, "\n".join(out) + "\n")


def apply_theme(environ=None):
    """Persist and apply the saved cursor theme and size outside Hyprland's Lua config.

    Hyprland itself reads the theme from the generated hyprland-settings.lua (hl.env).
    Here: GTK 3/4 settings.ini, ~/.icons/default/index.theme, gsettings, environment.d,
    and hyprctl setcursor for the running session.
    """
    env = os.environ if environ is None else environ
    state = read_state(environ)
    theme = state["theme"]
    size = state["theme_size"]
    result = {"theme": theme, "size": size, "written": [], "errors": []}
    cfg = config_home(env)

    for gtk in ("gtk-3.0", "gtk-4.0"):
        path = os.path.join(cfg, gtk, "settings.ini")
        try:
            _set_ini_keys(
                path,
                {"gtk-cursor-theme-name": theme, "gtk-cursor-theme-size": str(size)},
                drop=("gtk-cursor-size",),
            )
            result["written"].append(path)
        except (CursorError, OSError) as err:
            result["errors"].append(str(err))

    default_index = os.path.join(home_dir(env), ".icons", "default", "index.theme")
    try:
        icons_dir = os.path.dirname(os.path.dirname(default_index))
        if _is_link(icons_dir):
            raise CursorError(f"refusing to write through symlink: {icons_dir}")
        _set_ini_keys(
            default_index,
            {"Inherits": theme},
            section="Icon Theme",
        )
        text = _read_text(default_index) or ""
        if "Name=" not in text:
            _set_ini_keys(default_index, {"Name": "Default"}, section="Icon Theme")
        result["written"].append(default_index)
    except (CursorError, OSError) as err:
        result["errors"].append(str(err))

    envd = os.path.join(cfg, "environment.d", "90-demiarch-cursor.conf")
    try:
        _atomic_write_text(
            envd,
            "# Written by Cursor settings. The chosen cursor theme for new sessions.\n"
            f"XCURSOR_THEME={theme}\nHYPRCURSOR_THEME={theme}\n"
            f"XCURSOR_SIZE={size}\nHYPRCURSOR_SIZE={size}\n",
        )
        result["written"].append(envd)
    except (CursorError, OSError) as err:
        result["errors"].append(str(err))

    for qt in ("qt5ct", "qt6ct"):
        path = os.path.join(cfg, qt, f"{qt}.conf")
        if os.path.isfile(path) and not _is_link(path):
            # qt5ct/qt6ct have no cursor keys; Qt reads XCURSOR_* from the environment.
            continue

    if shutil.which("gsettings", path=env.get("PATH")):
        _run(["gsettings", "set", "org.gnome.desktop.interface", "cursor-theme", theme], env)
        _run(["gsettings", "set", "org.gnome.desktop.interface", "cursor-size", str(size)], env)
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        live_size = state["size"] if state["enabled"] and state["size"] > 0 else size
        result["setcursor"] = _run(["hyprctl", "setcursor", theme, str(live_size)], env)
    return result


# ───────────────────────────────────────────────────────────────────── import ──
def _check_member_name(name):
    if not name or "\x00" in name:
        raise CursorError("archive member with an empty name or NUL byte")
    if "\\" in name:
        raise CursorError(f"archive member uses backslashes: {name!r}")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise CursorError(f"archive member has an absolute path: {name!r}")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise CursorError(f"archive member escapes the archive: {name!r}")
    if len(parts) > MAX_DEPTH:
        raise CursorError(f"archive member is nested too deeply: {name!r}")
    return parts


def _safe_join(root, parts):
    target = os.path.join(root, *parts)
    norm_root = os.path.normpath(root)
    if os.path.commonpath([norm_root, os.path.normpath(target)]) != norm_root:
        raise CursorError(f"archive member escapes the staging folder: {'/'.join(parts)!r}")
    return target


class _Budget:
    def __init__(self):
        self.total = 0
        self.members = 0

    def member(self):
        self.members += 1
        if self.members > MAX_MEMBERS:
            raise CursorError(f"archive has more than {MAX_MEMBERS} entries")

    def add(self, count, file_bytes, name):
        if file_bytes > MAX_FILE_BYTES:
            raise CursorError(f"archive member is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB: {name!r}")
        self.total += count
        if self.total > MAX_TOTAL_BYTES:
            raise CursorError(f"archive unpacks to more than {MAX_TOTAL_BYTES // (1024 * 1024)} MB")


def _make_parents(root, parts):
    current = root
    for part in parts:
        current = os.path.join(current, part)
        if os.path.lexists(current):
            if not os.path.isdir(current) or os.path.islink(current):
                raise CursorError(f"archive path goes through a non-folder: {part!r}")
        else:
            os.mkdir(current, 0o755)


def _write_stream(target, reader, budget, name):
    if os.path.lexists(target):
        raise CursorError(f"archive has a duplicate entry: {name!r}")
    written = 0
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as out:
        while True:
            chunk = reader.read(CHUNK)
            if not chunk:
                break
            written += len(chunk)
            budget.add(len(chunk), written, name)
            out.write(chunk)


def _extract_tar(fileobj, root, budget):
    with tarfile.open(fileobj=fileobj, mode="r:") as tf:
        _extract_tar_members(tf, root, budget)


def _extract_tar_members(tf, root, budget):
    links = []
    for member in tf:
            budget.member()
            parts = _check_member_name(member.name)
            if not parts:
                continue
            target = _safe_join(root, parts)
            if member.isdir():
                _make_parents(root, parts)
            elif member.isreg():
                if member.size > MAX_FILE_BYTES:
                    raise CursorError(f"archive member is larger than 32 MB: {member.name!r}")
                _make_parents(root, parts[:-1])
                src = tf.extractfile(member)
                if src is None:
                    raise CursorError(f"cannot read archive member: {member.name!r}")
                _write_stream(target, src, budget, member.name)
            elif member.issym() or member.islnk():
                links.append((member, parts, target))
            else:
                raise CursorError(f"archive contains a special file: {member.name!r}")
    for member, parts, target in links:
        link = member.linkname
        if not link or "\x00" in link or "\\" in link or link.startswith("/"):
            raise CursorError(f"archive link has an unsafe target: {member.name!r}")
        if member.islnk():
            link_parts = _check_member_name(link)
            source = _safe_join(root, link_parts)
            if not os.path.isfile(source) or os.path.islink(source):
                raise CursorError(f"archive hard link points outside its files: {member.name!r}")
        _make_parents(root, parts[:-1])
        if os.path.lexists(target):
            raise CursorError(f"archive has a duplicate entry: {member.name!r}")
        if member.issym():
            os.symlink(link, target)
        else:
            os.link(source, target)


def _extract_zip(path, root, budget):
    links = []
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            budget.member()
            name = info.filename
            parts = _check_member_name(name)
            if not parts:
                continue
            target = _safe_join(root, parts)
            mode = (info.external_attr >> 16) & 0xFFFF
            kind = stat.S_IFMT(mode)
            if name.endswith("/"):
                _make_parents(root, parts)
                continue
            if kind == stat.S_IFLNK:
                links.append((info, parts, target))
                continue
            if kind not in (0, stat.S_IFREG):
                raise CursorError(f"archive contains a special file: {name!r}")
            _make_parents(root, parts[:-1])
            with zf.open(info) as src:
                _write_stream(target, src, budget, name)
    for info, parts, target in links:
        with zipfile.ZipFile(path) as zf:
            link = zf.read(info).decode("utf-8", "replace")
        if not link or "\x00" in link or "\\" in link or link.startswith("/"):
            raise CursorError(f"archive link has an unsafe target: {info.filename!r}")
        _make_parents(root, parts[:-1])
        if os.path.lexists(target):
            raise CursorError(f"archive has a duplicate entry: {info.filename!r}")
        os.symlink(link, target)


def _copy_folder(src, root, budget):
    """Copy an unpacked folder into staging without following symlinks."""
    links = []
    base_depth = src.rstrip(os.sep).count(os.sep)
    for current, dirs, files in os.walk(src, followlinks=False):
        rel = os.path.relpath(current, src)
        rel_parts = [] if rel == "." else rel.split(os.sep)
        if current.count(os.sep) - base_depth > MAX_DEPTH:
            raise CursorError("folder is nested too deeply")
        for d in list(dirs):
            full = os.path.join(current, d)
            budget.member()
            if os.path.islink(full):
                dirs.remove(d)
                links.append((full, rel_parts + [d]))
            else:
                _make_parents(root, rel_parts + [d])
        for f in files:
            full = os.path.join(current, f)
            budget.member()
            parts = rel_parts + [f]
            _check_member_name("/".join(parts))
            st = os.lstat(full)
            if stat.S_ISLNK(st.st_mode):
                links.append((full, parts))
            elif stat.S_ISREG(st.st_mode):
                if st.st_size > MAX_FILE_BYTES:
                    raise CursorError(f"file is larger than 32 MB: {f!r}")
                _make_parents(root, parts[:-1])
                with open(full, "rb") as fh:
                    _write_stream(_safe_join(root, parts), fh, budget, f)
            else:
                raise CursorError(f"folder contains a special file: {f!r}")
    for full, parts in links:
        link = os.readlink(full)
        if not link or "\x00" in link or link.startswith("/") or "\\" in link:
            raise CursorError(f"symlink has an unsafe target: {'/'.join(parts)!r}")
        _make_parents(root, parts[:-1])
        target = _safe_join(root, parts)
        if not os.path.lexists(target):
            os.symlink(link, target)


def _verify_links(root):
    real_root = os.path.realpath(root)
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = os.path.join(current, name)
            if not os.path.islink(path):
                continue
            target = os.readlink(path)
            if target.startswith("/") or "\\" in target:
                raise CursorError(f"symlink points outside the theme: {name!r}")
            resolved = os.path.realpath(path)
            if os.path.commonpath([real_root, resolved]) != real_root:
                raise CursorError(f"symlink escapes the theme folder: {name!r} -> {target!r}")


def _archive_kind(path):
    low = path.lower()
    if low.endswith(".zip"):
        return "zip"
    if low.endswith((".tar.zst", ".tzst")):
        return "zst"
    if low.endswith(ARCHIVE_SUFFIXES):
        return "tar"
    return None


def _stage_source(path, stage, budget):
    if os.path.islink(path):
        raise CursorError(f"refusing a symlinked source: {path}")
    if os.path.isdir(path):
        _copy_folder(path, stage, budget)
        return
    if not os.path.isfile(path):
        raise CursorError(f"not a file or folder: {path}")
    kind = _archive_kind(path)
    if kind is None:
        raise CursorError(
            "unsupported format; use .tar.gz, .tar.xz, .tar.bz2, .tar.zst, .zip, or a folder"
        )
    if kind == "zip":
        try:
            _extract_zip(path, stage, budget)
        except zipfile.BadZipFile as exc:
            raise CursorError(f"not a valid zip archive: {path}") from exc
        return
    if kind == "zst":
        if shutil.which("zstd") is None:
            raise CursorError("zstd is not installed, so .tar.zst archives cannot be opened")
        # Decompress to a private temporary file (not a pipe) so tarfile can seek, and stop
        # early once the decompressed tar passes the total size limit.
        fd, tmp_tar = tempfile.mkstemp(prefix="demiarch-cursor-", suffix=".tar")
        proc = subprocess.Popen(["zstd", "-dc", "--", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            total = 0
            with os.fdopen(fd, "wb") as out:
                while True:
                    chunk = proc.stdout.read(CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_TOTAL_BYTES + 8 * 1024 * 1024:
                        proc.kill()
                        raise CursorError("archive unpacks to more than 100 MB")
                    out.write(chunk)
            proc.stdout.close()
            if proc.wait() != 0:
                raise CursorError(f"zstd could not decompress: {path}")
            try:
                with tarfile.open(tmp_tar, "r:") as tf:
                    _extract_tar_members(tf, stage, budget)
            except tarfile.TarError as exc:
                raise CursorError(f"not a valid tar archive: {path}") from exc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            try:
                os.unlink(tmp_tar)
            except OSError:
                pass
        return
    try:
        with tarfile.open(path, "r:*") as tf:
            _extract_tar_members(tf, stage, budget)
    except tarfile.TarError as exc:
        raise CursorError(f"not a valid tar archive: {path}") from exc
    except (OSError, EOFError) as exc:
        raise CursorError(f"cannot read archive: {path} ({exc})") from exc


def _theme_roots(stage):
    """Find theme folders in the staging folder: the root, children, or inside wrappers."""
    roots = []

    def walk(path, depth):
        if theme_kinds(path):
            roots.append(path)
            return
        if depth >= MAX_THEME_DEPTH:
            return
        try:
            entries = sorted(os.listdir(path))
        except OSError:
            return
        for name in entries:
            child = os.path.join(path, name)
            if name == "__MACOSX" or os.path.islink(child) or not os.path.isdir(child):
                continue
            walk(child, depth + 1)

    walk(stage, 0)
    return roots


def _name_from_source(path):
    base = os.path.basename(os.path.normpath(path))
    low = base.lower()
    for suffix in ARCHIVE_SUFFIXES:
        if low.endswith(suffix):
            base = base[: -len(suffix)]
            break
    return base


def _check_install_parent(parent):
    # Refuse a symlinked ~/.local/share, ~/.local/share/icons, or ~/.local.
    probe = parent
    home = home_dir()
    while True:
        if _is_link(probe):
            raise CursorError(f"refusing symlinked folder: {probe}")
        if os.path.normpath(probe) in (os.path.normpath(home), "/"):
            break
        nxt = os.path.dirname(probe)
        if nxt == probe:
            break
        probe = nxt
    if os.path.lexists(parent) and not os.path.isdir(parent):
        raise CursorError(f"not a folder: {parent}")
    os.makedirs(parent, exist_ok=True)


def install_themes(path, environ=None, replace=True):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.lexists(path):
        raise CursorError(f"no such file or folder: {path}")
    parent = install_dir(environ)
    _check_install_parent(parent)
    stage = tempfile.mkdtemp(prefix=".cursor-import.", dir=parent)
    installed = []
    try:
        budget = _Budget()
        _stage_source(path, stage, budget)
        roots = _theme_roots(stage)
        if not roots:
            raise CursorError(
                "no cursor theme found (need cursors/ with index.theme, or hyprcursors/ with manifest.hl)"
            )
        # Check symlinks against each theme root, not the staging folder: a theme inside a
        # wrapper folder is moved out of the wrapper, so a link that stays inside staging
        # could still climb out of the installed theme.
        for root in roots:
            _verify_links(root)
        planned = []
        for root in roots:
            name = os.path.basename(root) if root != stage else _name_from_source(path)
            if not THEME_NAME_RE.match(name) or name.startswith("."):
                raise CursorError(f"invalid theme folder name: {name!r}")
            planned.append((root, name))
        names = [n for _, n in planned]
        if len(set(names)) != len(names):
            raise CursorError("archive contains two themes with the same name")
        for root, name in planned:
            dest = os.path.join(parent, name)
            if os.path.lexists(dest):
                if os.path.islink(dest):
                    raise CursorError(f"refusing to replace a symlink: {dest}")
                if not replace:
                    raise CursorError(f"cursor theme already installed: {name}")
            # The backup sits beside the staging folder, never inside it: a folder import
            # whose root is the theme installs the staging folder itself.
            hold = tempfile.mkdtemp(prefix=".cursor-old.", dir=parent)
            backup = os.path.join(hold, name)
            moved_old = False
            if os.path.lexists(dest):
                os.rename(dest, backup)
                moved_old = True
            try:
                os.rename(root, dest)
            except BaseException:
                if moved_old:
                    os.rename(backup, dest)
                shutil.rmtree(hold, ignore_errors=True)
                raise
            shutil.rmtree(hold, ignore_errors=True)
            os.chmod(dest, 0o755)
            installed.append({"name": name, "path": dest, "kinds": theme_kinds(dest)})
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return installed


def _check_no_symlink_parents(path, environ=None):
    """Refuse PATH if it or any folder above it up to $HOME is a symlink."""
    probe = path
    home = os.path.normpath(home_dir(environ))
    while True:
        if _is_link(probe):
            raise CursorError(f"refusing symlinked folder: {probe}")
        if os.path.normpath(probe) in (home, "/"):
            break
        nxt = os.path.dirname(probe)
        if nxt == probe:
            break
        probe = nxt


def remove_theme(name, environ=None):
    name = str(name).strip()
    if not THEME_NAME_RE.match(name) or name in (".", "..") or "/" in name:
        raise CursorError(f"invalid theme name: {name!r}")
    if name == GENERATED_THEME:
        raise CursorError(
            f"{GENERATED_THEME} is the generated cursor theme and cannot be removed"
        )
    removed = []
    bases = user_icon_dirs(environ)
    # Check every folder from the icon dir up to $HOME before removing anything, so a
    # symlinked ~/.local/share (or ~/.local) cannot redirect the removal.
    for base in bases:
        _check_no_symlink_parents(base, environ)
    for base in bases:
        path = os.path.join(base, name)
        if not os.path.lexists(path):
            continue
        if os.path.islink(path):
            os.unlink(path)
        elif os.path.isdir(path):
            shutil.rmtree(path)
        else:
            raise CursorError(f"not a theme folder: {path}")
        removed.append(path)
    if not removed:
        if any(os.path.isdir(os.path.join(d, name)) for d in system_icon_dirs(environ)):
            raise CursorError(f"{name} is a system cursor theme and cannot be removed")
        raise CursorError(f"cursor theme not installed: {name}")
    state = read_state(environ)
    if state["theme"] == name and find_theme(name, environ) is None:
        # reset_setting already reloads Hyprland when the override was removed.
        store.reset_setting(THEME_KEY, environ)
    apply_theme(environ)
    return removed


# ──────────────────────────────────────────────────────────────────────── GUI ──
def run_gui(host=None, loop=True):
    import demiarch_gtk as dg

    # Default class org.demiarch.float, so utilities-float in rules.lua floats and centres it.
    dg.init()
    from gi.repository import Gtk

    class CursorWindow:
        def __init__(self, host=None):
            self.loading = True
            # host: an EmbeddedSettingsPage of the combined Settings window (#661).
            self.win = host if host is not None else dg.SettingsWindow(
                "Cursor", 720, 680, subtitle="demiarch-cursor, cursor themes, and theme import"
            )
            _scroll, self.body = dg.scrolled_card_list(self.win, spacing=12)
            self.cards = []

            # Card 1: demiarch-cursor. Header, switch row, size spin, morph style dropdown,
            # then the morph duration spin, so the card still ends with a spin.
            card = self.card()
            self.heading(card, "demiarch-cursor", "The themed pointer that morphs between shapes.")
            self.enabled_switch = Gtk.Switch()
            self.enabled_switch.set_valign(Gtk.Align.CENTER)
            self.enabled_switch.connect("state-set", self.on_enabled)
            card.pack_start(self.row("Use demiarch-cursor", self.enabled_switch), False, False, 0)
            self.size_spin = self.spin(0, 128, self.on_size)
            card.pack_start(
                self.row("Size", self.size_spin, "0 follows the cursor theme size."), False, False, 0
            )
            self.morph_style_combo = Gtk.ComboBoxText()
            self.morph_style_combo.append("parametric", "Parametric")
            self.morph_style_combo.append("blend", "SDF Blend")
            self.morph_style_combo.set_active_id(DEFAULT_MORPH_STYLE)
            self.morph_style_combo.connect("changed", self.on_morph_style)
            card.pack_start(
                self.row(
                    "Morph style",
                    self.morph_style_combo,
                    "Parametric keeps ring shapes in one piece; SDF Blend is the linear blend.",
                ),
                False,
                False,
                0,
            )
            self.morph_spin = self.spin(0, 1000, self.on_morph)
            card.pack_start(
                self.row("Morph duration", self.morph_spin, "Milliseconds; 0 turns morphing off."),
                False,
                False,
                0,
            )

            # Card 2: themes. Starts with the theme list, ends with the theme size spin.
            card = self.card()
            self.heading(card, "Cursor theme", "Used when demiarch-cursor is off, and by apps.")
            self.theme_list = Gtk.ListBox()
            self.theme_list.set_selection_mode(Gtk.SelectionMode.NONE)
            card.pack_start(self.theme_list, False, False, 0)
            self.theme_size_spin = self.spin(8, 256, self.on_theme_size)
            card.pack_start(self.row("Theme size", self.theme_size_spin), False, False, 0)

            # Card 3: import. Buttons only.
            card = self.card()
            self.heading(
                card,
                "Import cursor theme",
                "Install a theme from a .tar.gz, .tar.xz, .tar.bz2, .tar.zst or .zip archive, or a folder.",
            )
            buttons = Gtk.Box(spacing=8)
            archive_btn = Gtk.Button(label="Import archive...")
            archive_btn.connect("clicked", self.on_import, False)
            folder_btn = Gtk.Button(label="Import folder...")
            folder_btn.connect("clicked", self.on_import, True)
            buttons.pack_start(archive_btn, False, False, 0)
            buttons.pack_start(folder_btn, False, False, 0)
            card.pack_start(buttons, False, False, 0)

            # Card 4: custom demiarch-cursor packs (#519). Starts with the pack list and
            # ends with import buttons, which differ from the theme radios above it.
            card = self.card()
            self.heading(
                card,
                "demiarch-cursor packs",
                "Custom packs in ~/.config/demiarch/cursors. States a pack leaves out use the built-in shapes.",
            )
            self.pack_list = Gtk.ListBox()
            self.pack_list.set_selection_mode(Gtk.SelectionMode.NONE)
            card.pack_start(self.pack_list, False, False, 0)
            pack_buttons = Gtk.Box(spacing=8)
            pack_archive = Gtk.Button(label="Import pack archive...")
            pack_archive.connect("clicked", self.on_pack_import, False)
            pack_folder = Gtk.Button(label="Import pack folder...")
            pack_folder.connect("clicked", self.on_pack_import, True)
            pack_buttons.pack_start(pack_archive, False, False, 0)
            pack_buttons.pack_start(pack_folder, False, False, 0)
            card.pack_start(pack_buttons, False, False, 0)

            self.refresh()
            self.loading = False
            self.win.show_all()

        def card(self):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            dg.style(box, "demiarch-card")
            self.body.pack_start(box, False, False, 0)
            self.cards.append(box)
            return box

        def heading(self, card, title, hint):
            lbl = Gtk.Label(label=title, xalign=0)
            dg.style(lbl, "name")
            card.pack_start(lbl, False, False, 0)
            sub = Gtk.Label(label=hint, xalign=0)
            sub.set_line_wrap(True)
            dg.style(sub, "demiarch-empty")
            card.pack_start(sub, False, False, 0)

        def row(self, label, widget, hint=None):
            row = Gtk.Box(spacing=10)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            name = Gtk.Label(label=label, xalign=0)
            name.set_line_wrap(True)
            dg.style(name, "name")
            texts.pack_start(name, False, False, 0)
            if hint:
                sub = Gtk.Label(label=hint, xalign=0)
                sub.set_line_wrap(True)
                dg.style(sub, "demiarch-empty")
                texts.pack_start(sub, False, False, 0)
            row.pack_start(texts, True, True, 0)
            row.pack_end(widget, False, False, 0)
            return row

        def spin(self, lower, upper, callback):
            adj = Gtk.Adjustment(value=lower, lower=lower, upper=upper, step_increment=1, page_increment=4)
            widget = Gtk.SpinButton(adjustment=adj, climb_rate=1, digits=0)
            widget.set_numeric(True)
            widget.set_width_chars(6)
            widget.connect("value-changed", callback)
            return widget

        def status(self, text, error=False):
            self.win.set_status(text, error=error)

        def refresh(self):
            with dg.preserve_scroll(dg.scrolled_ancestor(self.theme_list)):
                was = self.loading
                self.loading = True
                try:
                    state = read_state()
                    self.enabled_switch.set_active(state["enabled"])
                    self.size_spin.set_value(state["size"])
                    self.morph_spin.set_value(state["morph_ms"])
                    self.morph_style_combo.set_active_id(state["morph_style"])
                    self.theme_size_spin.set_value(state["theme_size"])
                    for child in self.theme_list.get_children():
                        self.theme_list.remove(child)
                    self.theme_rows = []
                    for theme in discover_themes():
                        row = Gtk.ListBoxRow()
                        box = Gtk.Box(spacing=8)
                        box.set_border_width(4)
                        radio = Gtk.RadioButton.new_with_label_from_widget(
                            self.theme_rows[0][1] if self.theme_rows else None, theme["name"]
                        )
                        radio.set_active(theme["name"] == state["theme"])
                        radio.connect("toggled", self.on_theme, theme["name"])
                        box.pack_start(radio, True, True, 0)
                        badge = Gtk.Label(label=", ".join(theme["kinds"]) + " · " + theme["scope"])
                        dg.style(badge, "demiarch-badge")
                        box.pack_start(badge, False, False, 0)
                        if theme["removable"] and theme["name"] != GENERATED_THEME:
                            remove = Gtk.Button(label="Remove")
                            remove.connect("clicked", self.on_remove, theme["name"])
                            box.pack_end(remove, False, False, 0)
                        row.add(box)
                        self.theme_list.add(row)
                        self.theme_rows.append((theme["name"], radio))
                    self.theme_list.show_all()
                    self.refresh_packs()
                finally:
                    self.loading = was

        def refresh_packs(self):
            with dg.preserve_scroll(dg.scrolled_ancestor(self.pack_list)):
                sys.path.insert(0, HERE)
                import cursor_packs

                for child in self.pack_list.get_children():
                    self.pack_list.remove(child)
                active = cursor_packs.active_pack()
                entries = [{"name": "builtin", "valid": True, "states": [], "builtin": True}]
                entries += cursor_packs.list_packs()
                self.pack_rows = []
                for pack in entries:
                    row = Gtk.ListBoxRow()
                    box = Gtk.Box(spacing=8)
                    box.set_border_width(4)
                    label = "Built-in shapes" if pack.get("builtin") else pack["name"]
                    radio = Gtk.RadioButton.new_with_label_from_widget(
                        self.pack_rows[0][1] if self.pack_rows else None, label
                    )
                    radio.set_active(pack["name"] == active)
                    if not pack["valid"]:
                        radio.set_sensitive(False)
                    radio.connect("toggled", self.on_pack, pack["name"])
                    box.pack_start(radio, True, True, 0)
                    if pack.get("builtin"):
                        badge_text = "default"
                    elif pack["valid"]:
                        badge_text = f"{len(pack['states'])} states"
                    else:
                        badge_text = "invalid"
                    badge = Gtk.Label(label=badge_text)
                    dg.style(badge, "demiarch-badge")
                    box.pack_start(badge, False, False, 0)
                    if not pack.get("builtin"):
                        remove = Gtk.Button(label="Remove")
                        remove.connect("clicked", self.on_pack_remove, pack["name"])
                        box.pack_end(remove, False, False, 0)
                    row.add(box)
                    self.pack_list.add(row)
                    self.pack_rows.append((pack["name"], radio))
                self.pack_list.show_all()

        def _apply(self, setting, value):
            if self.loading:
                return
            try:
                set_value(setting, value)
            except (CursorError, OSError) as err:
                self.status(str(err), True)
            else:
                self.status(f"Saved {setting}")
            self.refresh()

        def on_enabled(self, _switch, state):
            self._apply("enabled", bool(state))
            return False

        def on_size(self, widget):
            value = widget.get_value_as_int()
            if 0 < value < 12:
                return
            self._apply("size", value)

        def on_morph(self, widget):
            self._apply("morph", widget.get_value_as_int())

        def on_morph_style(self, widget):
            style = widget.get_active_id()
            if style:
                self._apply("morph-style", style)

        def on_theme_size(self, widget):
            self._apply("theme-size", widget.get_value_as_int())

        def on_theme(self, radio, name):
            if radio.get_active():
                self._apply("theme", name)

        def on_remove(self, _button, name):
            try:
                remove_theme(name)
            except (CursorError, OSError) as err:
                self.status(str(err), True)
            else:
                self.status(f"Removed {name}")
            self.refresh()

        def on_pack(self, radio, name):
            if self.loading or not radio.get_active():
                return
            sys.path.insert(0, HERE)
            import cursor_packs

            try:
                cursor_packs.select_pack(name)
            except (cursor_packs.PackError, OSError) as err:
                self.status(str(err), True)
            else:
                self.status("Built-in shapes selected" if name == "builtin" else f"Selected pack {name}")
            self.refresh()

        def on_pack_remove(self, _button, name):
            sys.path.insert(0, HERE)
            import cursor_packs

            try:
                cursor_packs.remove_pack(name)
            except (cursor_packs.PackError, OSError) as err:
                self.status(str(err), True)
            else:
                self.status(f"Removed pack {name}")
            self.refresh()

        def on_pack_import(self, _button, folder):
            sys.path.insert(0, HERE)
            import cursor_packs

            action = Gtk.FileChooserAction.SELECT_FOLDER if folder else Gtk.FileChooserAction.OPEN
            dialog = Gtk.FileChooserDialog(
                title="Import demiarch-cursor pack", transient_for=getattr(self.win, "window", self.win), action=action
            )
            dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Import", Gtk.ResponseType.OK)
            response = dialog.run()
            path = dialog.get_filename()
            dialog.destroy()
            if response != Gtk.ResponseType.OK or not path:
                return
            try:
                result = cursor_packs.install_pack(path)
            except (cursor_packs.PackError, OSError) as err:
                self.status(str(err), True)
            else:
                self.status(f"Installed pack {result['name']}")
            self.refresh()

        def on_import(self, _button, folder):
            action = Gtk.FileChooserAction.SELECT_FOLDER if folder else Gtk.FileChooserAction.OPEN
            dialog = Gtk.FileChooserDialog(
                title="Import cursor theme", transient_for=getattr(self.win, "window", self.win), action=action
            )
            dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Import", Gtk.ResponseType.OK)
            response = dialog.run()
            path = dialog.get_filename()
            dialog.destroy()
            if response != Gtk.ResponseType.OK or not path:
                return
            try:
                installed = install_themes(path)
            except (CursorError, OSError) as err:
                self.status(str(err), True)
            else:
                self.status("Installed " + ", ".join(t["name"] for t in installed))
            self.refresh()

    app = CursorWindow(host)
    if host is not None or not loop:
        return app
    Gtk.main()


# ──────────────────────────────────────────────────────────────────────── CLI ──
def _print_status(as_json):
    state = read_state()
    theme = find_theme(state["theme"])
    state["theme_installed"] = theme is not None
    if as_json:
        print(json.dumps(state, indent=2, sort_keys=True))
        return
    print(f"demiarch-cursor: {'on' if state['enabled'] else 'off'}")
    print(f"size: {state['size']}")
    print(f"morph: {state['morph_ms']}")
    print(f"morph-style: {state['morph_style']}")
    print(f"theme: {state['theme']}" + ("" if theme else " (not installed)"))
    print(f"theme-size: {state['theme_size']}")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        try:
            run_gui()
        except (ImportError, ValueError) as err:
            print(f"cursor-settings: GTK3 is not available ({err})", file=sys.stderr)
            return 1
        return 0
    cmd, rest = args[0], args[1:]
    if cmd in ("pack", "packs"):
        sys.path.insert(0, HERE)
        import cursor_packs

        return cursor_packs.main(rest)
    as_json = "--json" in rest
    rest = [a for a in rest if a != "--json"]
    try:
        if cmd in ("-h", "--help", "help"):
            print(__doc__.strip())
            return 0
        if cmd == "status" and not rest:
            _print_status(as_json)
            return 0
        if cmd == "list" and not rest:
            themes = discover_themes()
            state = read_state()
            for theme in themes:
                theme["active"] = theme["name"] == state["theme"]
            if as_json:
                print(json.dumps(themes, indent=2, sort_keys=True))
            else:
                for theme in themes:
                    mark = "*" if theme["active"] else " "
                    scope = "user" if theme["removable"] else "system"
                    print(f"{mark} {theme['name']}\t{','.join(theme['kinds'])}\t{scope}")
            return 0
        if cmd == "set" and len(rest) == 2:
            norm, reloaded, _applied = set_value(rest[0], rest[1])
            shown = ("on" if norm else "off") if isinstance(norm, bool) else norm
            print(f"{rest[0]} = {shown}" + (" (Hyprland reloaded)" if reloaded else ""))
            return 0
        if cmd == "reset" and len(rest) == 1:
            removed, _reloaded = reset_value(rest[0])
            print(f"{rest[0]} reset" if removed else f"{rest[0]} already default")
            return 0
        if cmd == "install" and len(rest) == 1:
            installed = install_themes(rest[0])
            if as_json:
                print(json.dumps(installed, indent=2, sort_keys=True))
            else:
                for theme in installed:
                    print(f"installed {theme['name']} ({', '.join(theme['kinds'])})")
            return 0
        if cmd == "remove" and len(rest) == 1:
            removed = remove_theme(rest[0])
            for path in removed:
                print(f"removed {path}")
            return 0
        if cmd == "apply" and not rest:
            result = apply_theme()
            print(f"applied {result['theme']} at size {result['size']}")
            for err in result["errors"]:
                print(f"cursor-settings: {err}", file=sys.stderr)
            return 1 if result["errors"] else 0
    except (CursorError, OSError) as err:
        if as_json and cmd == "install":
            print(json.dumps({"error": str(err)}))
        print(f"cursor-settings: {err}", file=sys.stderr)
        return 1
    print(__doc__.strip(), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
