#!/usr/bin/env python3
"""Native GTK3 + gtk-layer-shell app launcher for demiArch.

Replaces rofi drun for Super+Space (centered modal) and the bottom-left Apps button
(--anchor southwest). Discovers XDG .desktop applications, filters and ranks them
live as you type, and launches the chosen app with a sanitized environment (stripping
libgtk-layer-shell from LD_PRELOAD so launched apps never inherit layer-shell).
"""

import ctypes
import errno
import fcntl
import json
import math
import importlib.util
import os
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field


def preload_gtk_layer_shell():
    """Load libgtk-layer-shell before GTK and libwayland-client are imported."""
    for name in ("libgtk-layer-shell.so.0", "libgtk-layer-shell.so"):
        try:
            ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
            return True
        except OSError:
            continue
    return False


# Only preload when running as a GUI app; unit tests that import helpers can set
# DEMIARCH_NO_GTK=1 to avoid initializing GTK/layer-shell.
LAYER_SHELL_PRELOADED = False
if os.environ.get("DEMIARCH_NO_GTK") != "1":
    LAYER_SHELL_PRELOADED = preload_gtk_layer_shell()

BAR_HEIGHT = 44
LAUNCHER_NAMESPACE = "demiarch-app-launcher"
BACKDROP_NAMESPACE = "demiarch-bar-panel-backdrop"
APP_CLASS = "org.demiarch.launcher"
VALID_ANCHORS = (
    "center",
    "north",
    "south",
    "east",
    "west",
    "northwest",
    "northeast",
    "southwest",
    "southeast",
)
SOUTH_ANCHORS = ("south", "southwest", "southeast")
CENTER_WIDTH = 640
CENTER_HEIGHT = 460
CORNER_WIDTH = 480
CORNER_HEIGHT = 520
CORNER_BIG = 10.0
ICON_SIZE = 28

DEFAULT_PALETTE = {
    "surface": "#131318",
    "container": "#1f1f25",
    "text": "#e4e1e9",
    "muted": "#918f9a",
    "primary": "#c1c1ff",
    "tertiary": "#e9b9d3",
    "urgent": "#ffb4ab",
    "on_primary": "#292a60",
    "on_tertiary": "#46263a",
}

_FIELD_CODES_DROP = frozenset({"%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%v", "%m", "%i"})
_TERMINAL_CANDIDATES = ("ghostty", "kitty", "alacritty", "foot", "wezterm", "xterm")


@dataclass
class DesktopApp:
    """Parsed XDG Application desktop entry."""

    desktop_id: str
    name: str
    exec_raw: str
    generic_name: str = ""
    comment: str = ""
    keywords: tuple = field(default_factory=tuple)
    icon: str = ""
    terminal: bool = False
    path: str = ""
    file_path: str = ""
    exec_basename: str = ""

    def __post_init__(self):
        if not self.exec_basename and self.exec_raw:
            try:
                parts = shlex.split(self.exec_raw)
            except ValueError:
                parts = self.exec_raw.split()
            for token in parts:
                if "=" in token and not token.startswith(("/", ".", "-")):
                    continue
                if token == "env":
                    continue
                self.exec_basename = os.path.basename(token)
                break


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def colors_path():
    return os.path.join(config_home(), "waybar", "colors.css")


def _secure_runtime_dir(environ=None):
    """Return XDG_RUNTIME_DIR, or a user-private 0700 fallback directory in /tmp."""
    env = os.environ if environ is None else environ
    xdg = env.get("XDG_RUNTIME_DIR")
    if xdg:
        return xdg
    uid = os.getuid()
    fallback = f"/tmp/demiarch-runtime-{uid}"
    try:
        os.mkdir(fallback, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(fallback)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o777) != 0o700:
        raise RuntimeError(
            f"unsafe runtime fallback directory {fallback!r}: "
            f"expected directory owned by uid {uid} with mode 0700"
        )
    return fallback


def runtime_dir():
    return _secure_runtime_dir()


def launcher_pidfile():
    return os.path.join(runtime_dir(), f"demiarch-app-launcher.{os.getuid()}.pid")


def daemon_pidfile():
    return os.path.join(runtime_dir(), f"demiarch-app-launcher-daemon.{os.getuid()}.pid")


def daemon_lockfile():
    return os.path.join(runtime_dir(), f"demiarch-app-launcher-daemon.{os.getuid()}.lock")


def daemon_socket_path():
    return os.path.join(runtime_dir(), f"demiarch-app-launcher.{os.getuid()}.sock")


def daemon_cmdfile():
    return os.path.join(runtime_dir(), f"demiarch-app-launcher.{os.getuid()}.cmd")


def file_signature(path):
    """Return (mtime_ns, size) for path, or None if missing/unreadable."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def write_pidfile(path=None):
    target = path or launcher_pidfile()
    try:
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(f"{os.getpid()}\n")
    except OSError:
        pass
    return target


def clear_pidfile(path=None):
    target = path or launcher_pidfile()
    try:
        with open(target, encoding="utf-8") as fh:
            stored = fh.read().strip()
    except OSError:
        return
    if stored != str(os.getpid()):
        return
    try:
        os.remove(target)
    except OSError:
        pass


def load_palette(path=None):
    """Read matugen colors from waybar/colors.css with demiArch defaults."""
    colors = dict(DEFAULT_PALETTE)
    try:
        with open(path or colors_path(), encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return colors
    for name, value in re.findall(
        r"@define-color\s+([A-Za-z_]+)\s+(#[0-9a-fA-F]{6})\s*;", text
    ):
        if name in colors:
            colors[name] = value
    return colors


def hex_to_rgba(hex_color, alpha=1.0):
    value = (hex_color or "#131318").lstrip("#")
    if len(value) != 6:
        return (0.075, 0.075, 0.094, alpha)
    try:
        r = int(value[0:2], 16) / 255.0
        g = int(value[2:4], 16) / 255.0
        b = int(value[4:6], 16) / 255.0
        return (r, g, b, alpha)
    except ValueError:
        return (0.075, 0.075, 0.094, alpha)


def parse_anchor_argv(argv):
    """Parse --anchor CORNER / --anchor=CORNER from argv. Returns (anchor, rest)."""
    anchor = "center"
    rest = []
    args = list(argv)
    i = 0
    while i < len(args):
        item = args[i]
        if item == "--anchor" and i + 1 < len(args):
            value = args[i + 1]
            i += 2
        elif item.startswith("--anchor="):
            value = item.split("=", 1)[1]
            i += 1
        else:
            rest.append(item)
            i += 1
            continue
        if value in VALID_ANCHORS:
            anchor = value
        else:
            print(
                f"app-launcher: unknown anchor '{value}', opening centred",
                file=sys.stderr,
            )
    return anchor, rest


def xdg_application_dirs(env=None):
    """Return XDG application directories in priority order (user first)."""
    environ = os.environ if env is None else env
    override = environ.get("DEMIARCH_APP_DIRS")
    if override:
        return [d for d in override.split(":") if d]

    dirs = []
    data_home = environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dirs.append(os.path.join(data_home, "applications"))

    data_dirs = environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for entry in data_dirs.split(":"):
        if entry:
            dirs.append(os.path.join(entry, "applications"))

    seen = set()
    unique = []
    for directory in dirs:
        norm = os.path.normpath(directory)
        if norm not in seen:
            seen.add(norm)
            unique.append(norm)
    return unique


def _walk_dir_mtimes(root, entries):
    try:
        st = os.stat(root)
    except OSError:
        entries.append((root, None, None))
        return
    entries.append((root, st.st_mtime_ns, st.st_ctime_ns))
    try:
        with os.scandir(root) as it:
            subdirs = sorted(
                entry.path for entry in it if entry.is_dir(follow_symlinks=False)
            )
    except OSError:
        return
    for subdir in subdirs:
        _walk_dir_mtimes(subdir, entries)


SETTINGS_REGISTRY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "settings-apps"
)


def settings_registry_files():
    try:
        names = sorted(os.listdir(SETTINGS_REGISTRY))
    except OSError:
        return []
    return [
        os.path.join(SETTINGS_REGISTRY, name)
        for name in names
        if name.startswith("demiarch-") and name.endswith(".desktop")
    ]


def settings_hub_files():
    """Resolved files of the settings apps the Settings Hub lists (settings.sh list)."""
    result = set()
    for path in settings_registry_files():
        fields = {}
        inside = False
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    line = raw.rstrip('\n').removesuffix('\r').lstrip()
                    if line.startswith("["):
                        section = line.rstrip() == "[Desktop Entry]"
                        if inside and not section:
                            break
                        inside = section
                    elif inside and "=" in line:
                        key, value = line.split("=", 1)
                        fields.setdefault(key.rstrip(), value.lstrip())
        except OSError:
            continue
        if (fields.get("Type") == "Application"
                and fields.get("Hidden") != "true"
                and fields.get("X-demiArch-Action")):
            result.add(os.path.realpath(path))
    return result


def apps_dir_signature(app_dirs=None, env=None):
    """Return a lightweight mtime signature for XDG .desktop directories and the Settings Hub."""
    roots = list(app_dirs) if app_dirs is not None else xdg_application_dirs(env=env)
    entries = []
    for root in roots:
        _walk_dir_mtimes(root, entries)
    for path in [SETTINGS_REGISTRY] + settings_registry_files():
        try:
            st = os.stat(path)
            entries.append((path, st.st_mtime_ns, st.st_ctime_ns))
        except OSError:
            entries.append((path, None, None))
    return tuple(entries)


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_pid(pid, timeout_s=0.3):
    if not _pid_alive(pid):
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return True
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.015)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return True
    return True


def dismiss_other_menus():
    """Dismiss any open demiarch_menu.py or rofi menu without spawning subprocesses."""
    uid = os.getuid()
    menu_dir = os.path.join(runtime_dir(), f"demiarch-menu-{uid}")
    menu_sock = os.path.join(menu_dir, "menu.sock")
    if os.path.exists(menu_sock):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.35)
                sock.connect(menu_sock)
                sock.sendall(b'{"cmd": "close"}\n')
                sock.shutdown(socket.SHUT_WR)
                sock.recv(256)
        except OSError:
            pass
    menu_active = os.path.join(menu_dir, "active.json")
    if os.path.exists(menu_active):
        try:
            with open(menu_active, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict) and not data.get("daemon"):
            pid = data.get("pid")
            if isinstance(pid, int) and pid > 1 and pid != os.getpid():
                try:
                    if os.stat(f"/proc/{pid}").st_uid == uid:
                        _terminate_pid(pid)
                except OSError:
                    pass
        if not (isinstance(data, dict) and data.get("daemon")):
            try:
                os.remove(menu_active)
            except OSError:
                pass

    # Close any open rofi process of this account.
    try:
        proc_entries = os.listdir("/proc")
    except OSError:
        return
    for name in proc_entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            with open(f"/proc/{pid}/comm", "rb") as fh:
                comm = fh.read().strip()
        except OSError:
            continue
        if comm == b"rofi":
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def _current_desktops(env=None):
    environ = os.environ if env is None else env
    raw = environ.get("XDG_CURRENT_DESKTOP", "")
    if not raw:
        return set()
    return {part.strip().lower() for part in raw.split(":") if part.strip()}


def _split_desktop_list(raw):
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(";") if item.strip())


def parse_desktop_file(file_path, desktop_id, current_desktops=None, which_fn=None):
    """Parse a single .desktop file.

    Returns (DesktopApp or None, masked_id: bool). When masked_id is True, the
    desktop_id was validly defined (e.g. Hidden=true or NoDisplay=true) and should
    shadow lower-priority directories.
    """
    which = which_fn or shutil.which
    in_entry = False
    fields = {}
    try:
        with open(file_path, encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    if in_entry:
                        break
                    in_entry = line == "[Desktop Entry]"
                    continue
                if not in_entry or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                if "[" in key:
                    continue
                if key not in fields:
                    fields[key] = value.strip()
    except OSError:
        return None, False

    if not fields:
        return None, False

    if fields.get("Hidden", "").lower() == "true":
        return None, True
    if fields.get("NoDisplay", "").lower() == "true":
        return None, True
    if fields.get("Type") != "Application":
        return None, True

    if current_desktops:
        only_show = {d.lower() for d in _split_desktop_list(fields.get("OnlyShowIn", ""))}
        if only_show and not (only_show & current_desktops):
            return None, True
        not_show = {d.lower() for d in _split_desktop_list(fields.get("NotShowIn", ""))}
        if not_show and (not_show & current_desktops):
            return None, True

    try_exec = fields.get("TryExec", "")
    if try_exec:
        if os.path.isabs(try_exec):
            if not (os.path.isfile(try_exec) and os.access(try_exec, os.X_OK)):
                return None, True
        elif which(try_exec) is None:
            return None, True

    name = fields.get("Name", "")
    exec_raw = fields.get("Exec", "")
    if not name or not exec_raw:
        return None, True

    app = DesktopApp(
        desktop_id=desktop_id,
        name=name,
        exec_raw=exec_raw,
        generic_name=fields.get("GenericName", ""),
        comment=fields.get("Comment", ""),
        keywords=_split_desktop_list(fields.get("Keywords", "")),
        icon=fields.get("Icon", ""),
        terminal=fields.get("Terminal", "").lower() == "true",
        path=fields.get("Path", ""),
        file_path=file_path,
    )
    return app, True



def _load_settings_modules():
    """settings-window.py and settings_search.py, or (None, None) if they cannot load."""
    here = os.path.dirname(os.path.realpath(__file__))
    loaded = []
    for filename, name in (("settings-window.py", "launcher_settings_window"),
                           ("settings_search.py", "launcher_settings_search")):
        path = os.path.join(here, filename)
        if not os.path.isfile(path):
            return None, None
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        except Exception:
            return None, None
        loaded.append(module)
    return loaded[0], loaded[1]


def settings_search_terms():
    """Keywords and page targets for the single launcher Settings entry.

    Terms come from the settings registry and the Settings search index, so a page
    name or a common word finds Settings without a separate launcher entry per page.
    """
    sw, search = _load_settings_modules()
    keywords = []
    targets = []  # (normalized term, page id, registry id or "")

    def add(term, page, ident=""):
        term = " ".join(str(term or "").casefold().split())
        if not term or term in ("settings", "setting"):
            return
        keywords.append(term)
        targets.append((term, page, ident))

    if sw is None or search is None:
        return tuple(dict.fromkeys(keywords)), targets

    registry = search.read_registry(sw)
    for ident, data in registry.items():
        page = sw.page_for_id(ident)
        if not page:
            continue
        add(data.get("Name", ""), page, ident)
        for word in data.get("Keywords", "").split(";"):
            add(word, page, ident)
        for word in data.get("Comment", "").replace(",", " ").split():
            if len(word) > 2:
                add(word, page)

    try:
        index = search.build_index(sw)
    except (OSError, ValueError, KeyError):
        index = []
    for entry in index:
        page = entry.get("page")
        if not page:
            continue
        add(entry.get("label", ""), page)
        add(entry.get("id", ""), page)
        for word in str(entry.get("keywords", "")).split():
            add(word, page)
        for word in str(entry.get("synonyms", "")).split():
            add(word, page)
    for page, words in getattr(search, "PAGE_SYNONYMS", {}).items():
        for word in words:
            add(word, page)
    return tuple(dict.fromkeys(keywords)), targets


def settings_page_for_query(query, targets):
    """Page id the Settings entry should open for this launcher query, or ""."""
    q = " ".join((query or "").casefold().split())
    if not q or q in ("settings", "setting"):
        return ""
    sw, search = _load_settings_modules()
    registry_exact = [page for term, page, ident in targets if ident and term == q]
    if registry_exact:
        if search is not None:
            for page, words in getattr(search, "PAGE_SYNONYMS", {}).items():
                if page in registry_exact and any(" ".join(str(w).casefold().split()) == q for w in words):
                    return page
        if q == "background" and "wallpaper" in registry_exact:
            return "wallpaper"
        return registry_exact[0]
    if sw is not None and search is not None:
        try:
            results = search.search(search.build_index(sw), query)
        except (OSError, ValueError, KeyError):
            results = []
        if results:
            page = results[0].get("page") or ""
            if page:
                return page
    # A registry name or keyword that is exactly the query wins over a setting
    # label elsewhere, so "background" opens Wallpaper and "mouse" opens Cursor.
    registry_exact = [page for term, page, ident in targets if ident and term == q]
    if registry_exact:
        return registry_exact[0]
    exact = [page for term, page, _ident in targets if term == q]
    if exact:
        return exact[0]
    prefix = [page for term, page, _ident in targets if term.startswith(q) or q in term]
    if prefix:
        return prefix[0]
    tokens = q.split()
    if len(tokens) > 1:
        hits = [page for term, page, _ident in targets if all(tok in term for tok in tokens)]
        if hits:
            return hits[0]
    return ""

def discover_apps(app_dirs=None, env=None, which_fn=None):
    """Discover all visible XDG applications, deduplicated by desktop-file ID."""
    directories = app_dirs if app_dirs is not None else xdg_application_dirs(env=env)
    desktops = _current_desktops(env=env)
    seen_ids = set()
    apps = []

    for base_dir in directories:
        if not os.path.isdir(base_dir):
            continue
        for root, dirnames, filenames in os.walk(base_dir, followlinks=True):
            dirnames.sort()
            filenames.sort()
            rel_root = os.path.relpath(root, base_dir)
            for fname in filenames:
                if not fname.endswith(".desktop"):
                    continue
                if rel_root == ".":
                    desktop_id = fname
                else:
                    desktop_id = rel_root.replace(os.sep, "-") + "-" + fname
                if desktop_id in seen_ids:
                    continue
                full_path = os.path.join(root, fname)
                app, valid = parse_desktop_file(
                    full_path,
                    desktop_id,
                    current_desktops=desktops,
                    which_fn=which_fn,
                )
                if valid:
                    seen_ids.add(desktop_id)
                if app is not None:
                    apps.append(app)

    # Settings pages live in the Settings window. Match the files themselves so unrelated
    # apps with similar names stay visible, and keep the registry links for other tools.
    in_hub = settings_hub_files()
    if in_hub:
        apps = [app for app in apps if os.path.realpath(app.file_path) not in in_hub]
        # One Settings entry; individual pages are found with the search in that window.
        settings_script = os.path.join(os.path.dirname(os.path.realpath(__file__)), "settings.sh")
        keywords, targets = settings_search_terms()
        entry = DesktopApp(
            desktop_id="demiarch-launcher-settings.desktop",
            name="Settings",
            exec_raw=shlex.join(["bash", settings_script, "window"]),
            icon="preferences-system",
            keywords=keywords,
            generic_name="Settings",
        )
        entry.settings_targets = targets
        entry.settings_script = settings_script
        apps.append(entry)

    apps.sort(key=lambda a: (a.name.casefold(), a.desktop_id.casefold()))
    return apps


def expand_exec_command(app, which_fn=None, env=None):
    """Build the argv list for launching a DesktopApp, stripping XDG field codes."""
    try:
        raw_tokens = shlex.split(app.exec_raw)
    except ValueError:
        raw_tokens = app.exec_raw.split()

    argv = []
    for token in raw_tokens:
        if token in _FIELD_CODES_DROP:
            continue
        if token == "%c":
            if app.name:
                argv.append(app.name)
            continue
        if token == "%k":
            if app.file_path:
                argv.append(app.file_path)
            continue
        # Handle embedded field codes (e.g. --uri=%u or %% literal percent).
        cleaned = token.replace("%%", "__DEMIARCH_LITERAL_PCT__")
        cleaned = cleaned.replace("%c", app.name).replace("%k", app.file_path)
        for code in _FIELD_CODES_DROP:
            cleaned = cleaned.replace(code, "")
        cleaned = cleaned.replace("__DEMIARCH_LITERAL_PCT__", "%")
        if cleaned:
            argv.append(cleaned)

    if not argv:
        return []

    if app.terminal:
        term = find_terminal(which_fn=which_fn, env=env)
        if term:
            return [term, "-e", *argv]
    return argv


def find_terminal(which_fn=None, env=None):
    """Find the preferred terminal emulator for Terminal=true entries."""
    which = which_fn or shutil.which
    environ = os.environ if env is None else env
    candidates = []
    env_term = environ.get("TERMINAL", "").strip()
    if env_term:
        candidates.append(env_term)
    candidates.extend(_TERMINAL_CANDIDATES)
    for candidate in candidates:
        resolved = which(candidate)
        if resolved:
            return resolved
    return None


def sanitized_child_env(anchor="center", base_env=None):
    """Return a child environment with libgtk-layer-shell stripped from LD_PRELOAD."""
    env = dict(os.environ if base_env is None else base_env)
    preload = env.get("LD_PRELOAD")
    if preload:
        kept = [
            entry
            for entry in re.split(r"[:\s]+", preload.strip())
            if entry and "libgtk-layer-shell" not in entry
        ]
        if kept:
            env["LD_PRELOAD"] = ":".join(kept)
        else:
            env.pop("LD_PRELOAD", None)
    env["DEMIARCH_ROFI_ANCHOR"] = anchor or "center"
    return env


def launch_app(app, anchor="center", which_fn=None, popen_fn=None, base_env=None, query=""):
    """Launch a DesktopApp detached with a sanitized environment."""
    argv = expand_exec_command(app, which_fn=which_fn, env=base_env)
    if argv and getattr(app, "desktop_id", "") == "demiarch-launcher-settings.desktop":
        page = settings_page_for_query(query, getattr(app, "settings_targets", ()))
        if page:
            argv = list(argv) + [page]
    if not argv:
        return False
    cwd = app.path if app.path and os.path.isdir(app.path) else None
    env = sanitized_child_env(anchor=anchor, base_env=base_env)
    popen = popen_fn or subprocess.Popen
    popen(
        argv,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    return True


def rank_apps(apps, query):
    """Filter and rank DesktopApp entries for a live search query.

    Priority:
      0. Prefix match on Name
      1. Word-start or substring match on Name
      2. Match on GenericName, Keywords, or Exec basename
      3. Match on Comment or multi-token match across all fields
    Tie-breaker: alphabetical by Name.
    """
    q = (query or "").strip().casefold()
    if not q:
        return sorted(apps, key=lambda a: (a.name.casefold(), a.desktop_id.casefold()))

    tokens = [t for t in q.split() if t]
    scored = []

    for app in apps:
        name_cf = app.name.casefold()
        generic_cf = app.generic_name.casefold()
        comment_cf = app.comment.casefold()
        exec_cf = app.exec_basename.casefold()
        keywords_cf = tuple(k.casefold() for k in app.keywords)

        score = None
        if name_cf.startswith(q):
            score = (0, len(name_cf), name_cf, app.desktop_id.casefold())
        elif q in name_cf:
            pos = name_cf.find(q)
            word_boundary = 0 if (pos == 0 or not name_cf[pos - 1].isalnum()) else 1
            score = (1, word_boundary, pos, name_cf, app.desktop_id.casefold())
        elif generic_cf.startswith(q):
            score = (2, 0, name_cf, app.desktop_id.casefold())
        elif exec_cf.startswith(q):
            score = (2, 1, name_cf, app.desktop_id.casefold())
        elif any(k.startswith(q) for k in keywords_cf):
            score = (2, 2, name_cf, app.desktop_id.casefold())
        elif q in generic_cf:
            score = (2, 3, name_cf, app.desktop_id.casefold())
        elif q in exec_cf or any(q in k for k in keywords_cf):
            score = (2, 4, name_cf, app.desktop_id.casefold())
        elif q in comment_cf:
            score = (3, 0, name_cf, app.desktop_id.casefold())
        elif len(tokens) > 1:
            haystack = " ".join((name_cf, generic_cf, " ".join(keywords_cf), exec_cf, comment_cf))
            if all(tok in haystack for tok in tokens):
                score = (3, 1, name_cf, app.desktop_id.casefold())

        if score is not None:
            scored.append((score, app))

    scored.sort(key=lambda item: item[0])
    return [app for _score, app in scored]


def frame_geometry_for_anchor(anchor):
    """Return (radii_tuple, visible_edges_dict, bottom_up) matching demiarch_menu.py.

    radii_tuple is (top_left, top_right, bottom_right, bottom_left).
    visible_edges_dict matches demiarch_menu.py's per-anchor border-width edges.
    """
    a = anchor if anchor in VALID_ANCHORS else "center"
    bottom_up = a in SOUTH_ANCHORS
    if a == "southwest":
        return (
            (0.0, CORNER_BIG, 0.0, 0.0),
            {"top": True, "right": True, "bottom": False, "left": False},
            bottom_up,
        )
    if a == "southeast":
        return (
            (CORNER_BIG, 0.0, 0.0, 0.0),
            {"top": True, "right": False, "bottom": False, "left": True},
            bottom_up,
        )
    if a == "northwest":
        return (
            (0.0, 0.0, CORNER_BIG, 0.0),
            {"top": False, "right": True, "bottom": True, "left": False},
            bottom_up,
        )
    if a == "northeast":
        return (
            (0.0, 0.0, 0.0, CORNER_BIG),
            {"top": False, "right": False, "bottom": True, "left": True},
            bottom_up,
        )
    if a == "south":
        return (
            (CORNER_BIG, CORNER_BIG, 0.0, 0.0),
            {"top": True, "right": True, "bottom": False, "left": True},
            bottom_up,
        )
    if a == "north":
        return (
            (0.0, 0.0, CORNER_BIG, CORNER_BIG),
            {"top": False, "right": True, "bottom": True, "left": True},
            bottom_up,
        )
    if a == "west":
        return (
            (0.0, CORNER_BIG, CORNER_BIG, 0.0),
            {"top": True, "right": True, "bottom": True, "left": False},
            bottom_up,
        )
    if a == "east":
        return (
            (CORNER_BIG, 0.0, 0.0, CORNER_BIG),
            {"top": True, "right": False, "bottom": True, "left": True},
            bottom_up,
        )
    return (
        (CORNER_BIG, CORNER_BIG, CORNER_BIG, CORNER_BIG),
        {"top": True, "right": True, "bottom": True, "left": True},
        False,
    )


def build_launcher_css(palette):
    """Build GTK3 CSS matching demiarch_menu.py's matugen theme 1:1."""
    return f"""
window.demiarch-launcher {{
  background-color: transparent;
  background-image: none;
}}
.demiarch-launcher .launcher-frame {{
  background-color: alpha({palette['surface']}, 0.88);
  color: {palette['text']};
  border-style: solid;
  border-color: alpha({palette['primary']}, 0.55);
  border-width: 2px;
  border-radius: 10px;
  padding: 10px;
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 11pt;
}}
.demiarch-launcher .launcher-frame.center {{
  border-radius: 10px;
  border-width: 2px;
}}
.demiarch-launcher .launcher-frame.northwest {{
  border-radius: 0 0 10px 0;
  border-width: 0 2px 2px 0;
}}
.demiarch-launcher .launcher-frame.northeast {{
  border-radius: 0 0 0 10px;
  border-width: 0 0 2px 2px;
}}
.demiarch-launcher .launcher-frame.southwest {{
  border-radius: 0 10px 0 0;
  border-width: 2px 2px 0 0;
}}
.demiarch-launcher .launcher-frame.southeast {{
  border-radius: 10px 0 0 0;
  border-width: 2px 0 0 2px;
}}
.demiarch-launcher .launcher-frame.north {{
  border-radius: 0 0 10px 10px;
  border-width: 0 2px 2px 2px;
}}
.demiarch-launcher .launcher-frame.south {{
  border-radius: 10px 10px 0 0;
  border-width: 2px 2px 0 2px;
}}
.demiarch-launcher .launcher-frame.west {{
  border-radius: 0 10px 10px 0;
  border-width: 2px 2px 2px 0;
}}
.demiarch-launcher .launcher-frame.east {{
  border-radius: 10px 0 0 10px;
  border-width: 2px 0 2px 2px;
}}
.demiarch-launcher * {{
  min-height: 0;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-launcher .launcher-search-box {{
  background-color: {palette['container']};
  color: {palette['text']};
  border: 1px solid alpha({palette['primary']}, 0.35);
  border-radius: 7px;
  padding: 2px 10px;
  margin-bottom: 6px;
}}
.demiarch-launcher .launcher-frame.bottom-up .launcher-search-box {{
  margin-bottom: 0;
  margin-top: 6px;
}}
.demiarch-launcher .launcher-search-box.focused {{
  border-color: {palette['primary']};
}}
.demiarch-launcher entry.launcher-entry {{
  background-color: transparent;
  background-image: none;
  color: {palette['text']};
  caret-color: {palette['primary']};
  border: none;
  padding: 4px 4px;
  font-size: 11pt;
  font-style: italic;
}}
.demiarch-launcher .launcher-search-icon {{
  color: {palette['primary']};
  padding-right: 4px;
}}
.demiarch-launcher .launcher-count {{
  color: {palette['muted']};
  font-size: 9pt;
  padding-left: 8px;
}}
.demiarch-launcher .demiarch-sort-button {{
  background: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
  color: {palette['muted']};
  padding: 2px 4px;
  margin: 0;
  min-height: 0;
  min-width: 0;
}}
.demiarch-launcher .demiarch-sort-button:hover {{
  color: {palette['primary']};
}}
.demiarch-launcher scrolledwindow,
.demiarch-launcher viewport,
.demiarch-launcher list {{
  background-color: transparent;
}}
.demiarch-launcher row.launcher-row {{
  background-color: transparent;
  border: 1px solid transparent;
  border-radius: 7px;
  padding: 7px 10px;
  margin: 2px 0;
  transition: background-color 80ms ease, border-color 80ms ease;
}}
.demiarch-launcher row.launcher-row:selected,
.demiarch-launcher row.launcher-row:selected:hover {{
  background-color: alpha({palette['primary']}, 0.22);
  background-image: none;
  border-color: {palette['primary']};
}}
/* Only the selected row is highlighted; hovering another row never draws a
   second highlight box. Pointer motion selects the row under the pointer. */
.demiarch-launcher row.launcher-row:hover:not(:selected) {{
  background-color: transparent;
  background-image: none;
  border-color: transparent;
}}
.demiarch-launcher row.launcher-row .app-name {{
  color: {palette['text']};
  font-weight: bold;
  font-style: italic;
}}
.demiarch-launcher row.launcher-row .app-desc {{
  color: {palette['muted']};
  font-size: 9.5pt;
  font-style: italic;
}}
.demiarch-launcher row.launcher-row:selected .app-name {{
  color: {palette['text']};
}}
.demiarch-launcher row.launcher-row:selected .app-desc {{
  color: {palette['muted']};
}}
.demiarch-launcher .launcher-empty {{
  color: {palette['muted']};
  font-size: 13px;
  padding: 28px 12px;
}}
.demiarch-launcher scrollbar {{
  background-color: transparent;
}}
.demiarch-launcher scrollbar slider {{
  background-color: alpha({palette['primary']}, 0.35);
  border-radius: 4px;
  min-width: 5px;
}}
.demiarch-launcher scrollbar slider:hover {{
  background-color: alpha({palette['primary']}, 0.65);
}}
"""


def _import_gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    gi.require_version("Pango", "1.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

    return Gdk, GdkPixbuf, GLib, Gtk, Pango


def _import_layer_shell():
    import gi

    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell

        return GtkLayerShell
    except (ImportError, ValueError):
        return None


def _import_panel_sort():
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import panel_sort

        return panel_sort
    except ImportError:
        return None


def _import_demiarch_gtk():
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import demiarch_gtk

        return demiarch_gtk
    except ImportError:
        return None


_SHARED_CSS_PROVIDER = None


def _apply_css_palette(palette):
    """Apply palette CSS to a single shared screen provider (never leaks providers)."""
    global _SHARED_CSS_PROVIDER
    Gdk, _GdkPixbuf, _GLib, Gtk, _Pango = _import_gtk()
    screen = Gdk.Screen.get_default()
    if _SHARED_CSS_PROVIDER is None:
        _SHARED_CSS_PROVIDER = Gtk.CssProvider()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen,
                _SHARED_CSS_PROVIDER,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 10,
            )
    _SHARED_CSS_PROVIDER.load_from_data(build_launcher_css(palette).encode("utf-8"))
    return _SHARED_CSS_PROVIDER


def create_launcher_window(
    anchor="center",
    apps=None,
    palette=None,
    initial_query="",
    daemon_mode=False,
    icon_cache=None,
    on_dismiss=None,
):
    """Construct and return the GTK3 AppLauncherWindow."""
    try:
        import cairo
    except ImportError:
        cairo = None

    Gdk, GdkPixbuf, GLib, Gtk, Pango = _import_gtk()
    LayerShell = _import_layer_shell()
    dg = _import_demiarch_gtk()

    GLib.set_prgname(APP_CLASS)
    Gdk.set_program_class(APP_CLASS)
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)

    pal = dict(palette) if palette is not None else load_palette()
    _apply_css_palette(pal)

    radii, visible_edges, bottom_up = frame_geometry_for_anchor(anchor)
    width = CENTER_WIDTH if anchor == "center" else CORNER_WIDTH
    height = CENTER_HEIGHT if anchor == "center" else CORNER_HEIGHT

    class LauncherFrame(Gtk.Box):
        """Pure GTK3 CSS outer frame matching demiarch_menu.py 1:1."""

        def __init__(self, initial_pal, initial_radii, initial_edges, initial_anchor="center", initial_bottom_up=False):
            super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self._pal = dict(initial_pal)
            self._radii = initial_radii
            self._visible_edges = dict(initial_edges)
            self._anchor = initial_anchor
            self._bottom_up = bool(initial_bottom_up)
            ctx = self.get_style_context()
            ctx.add_class("launcher-frame")
            ctx.add_class(self._anchor)
            if self._bottom_up:
                ctx.add_class("bottom-up")

        def set_palette(self, new_pal):
            self._pal = dict(new_pal)
            self.queue_draw()

        def update_geometry(self, new_radii, new_edges, new_anchor=None, new_bottom_up=None):
            self._radii = new_radii
            self._visible_edges = dict(new_edges)
            ctx = self.get_style_context()
            if new_anchor is not None and new_anchor != self._anchor:
                ctx.remove_class(self._anchor)
                self._anchor = new_anchor
                ctx.add_class(self._anchor)
            if new_bottom_up is not None and bool(new_bottom_up) != self._bottom_up:
                self._bottom_up = bool(new_bottom_up)
                if self._bottom_up:
                    ctx.add_class("bottom-up")
                else:
                    ctx.remove_class("bottom-up")
            self.queue_draw()

    class AppLauncherWindow(Gtk.Window):
        def __init__(self):
            super().__init__(title="App Launcher")
            self.anchor = anchor
            self.bottom_up = bottom_up
            if dg is not None and hasattr(dg, "track_panel_clearance"):
                # Reported while shown in a corner; hiding the drawer unmaps it and clears
                # the report, and showing it again reports the current anchor (#384).
                dg.track_panel_clearance(self, lambda: self.anchor)
            self.palette = dict(pal)
            self.all_apps = list(apps) if apps is not None else discover_apps()
            self.filtered_apps = []
            self._icon_theme = Gtk.IconTheme.get_default()
            self._icon_cache = icon_cache if icon_cache is not None else {}
            self._backdrop = None
            self._closing = False
            self._daemon_mode = bool(daemon_mode)
            self._open = False
            self._focus_out_source_id = None
            self._rows_dirty = False
            self._sorted_rows_state = None
            self._layer_shell_initialized = False
            self._placer = None
            self._placement_guard_until = 0.0
            self._pointer_inside = False
            self._pointer_entered = False
            self._leave_close_source = None
            self._on_dismiss = on_dismiss
            self._launch_fn = launch_app
            self._width = width
            self._height = height

            self.set_decorated(False)
            self.set_app_paintable(True)
            visual = self.get_screen().get_rgba_visual()
            if visual is not None:
                self.set_visual(visual)
            self.get_style_context().add_class("demiarch-launcher")
            self.set_default_size(self._width, self._height)
            self.set_size_request(self._width, self._height)

            self.frame = LauncherFrame(
                self.palette, radii, visible_edges, initial_anchor=anchor, initial_bottom_up=bottom_up
            )
            self.add(self.frame)

            self.outer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.frame.pack_start(self.outer_box, True, True, 0)

            # Search bar
            self.search_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            self.search_box.get_style_context().add_class("launcher-search-box")

            search_icon = Gtk.Image.new_from_icon_name("edit-find-symbolic", Gtk.IconSize.MENU)
            search_icon.get_style_context().add_class("launcher-search-icon")
            self.search_box.pack_start(search_icon, False, False, 0)

            self.entry = Gtk.Entry()
            self.entry.set_placeholder_text("Search applications...")
            self.entry.set_has_frame(False)
            self.entry.get_style_context().add_class("launcher-entry")
            self.entry.connect("changed", self._on_search_changed)
            self.entry.connect("activate", self._on_entry_activate)
            self.entry.connect("focus-in-event", self._on_entry_focus_in)
            self.entry.connect("focus-out-event", self._on_entry_focus_out)
            self.search_box.pack_start(self.entry, True, True, 0)

            # Sort button to the right of the search field (#603), shared with the Settings Hub.
            self.sort_button = None
            panel_sort = _import_panel_sort()
            if panel_sort is not None:
                self.sort_button = panel_sort.make_sort_button(
                    panel_sort.PANEL_LAUNCHER, self._on_sort_changed, Gtk, search=self.entry
                )
                self.search_box.pack_end(self.sort_button, False, False, 0)

            self.count_label = Gtk.Label(label="")
            self.count_label.get_style_context().add_class("launcher-count")
            self.search_box.pack_end(self.count_label, False, False, 0)


            # Scrollable app list
            self.scrolled = Gtk.ScrolledWindow()
            self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.scrolled.set_vexpand(True)

            self.listbox = Gtk.ListBox()
            self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
            self.listbox.set_activate_on_single_click(True)
            self.listbox.set_valign(Gtk.Align.END if self.bottom_up else Gtk.Align.START)
            self.listbox.connect("row-activated", self._on_row_activated)
            self.listbox.add_events(
                Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
            )
            self.listbox.connect("motion-notify-event", self._on_listbox_motion)
            self.scrolled.add(self.listbox)
            self._last_pointer_root = None

            self.empty_label = Gtk.Label(label="No matching applications")
            self.empty_label.get_style_context().add_class("launcher-empty")
            self.empty_label.set_valign(Gtk.Align.END if self.bottom_up else Gtk.Align.START)
            self.listbox.set_placeholder(self.empty_label)
            self.empty_label.show()

            if bottom_up:
                self.outer_box.pack_start(self.scrolled, True, True, 0)
                self.outer_box.pack_start(self.search_box, False, False, 0)
            else:
                self.outer_box.pack_start(self.search_box, False, False, 0)
                self.outer_box.pack_start(self.scrolled, True, True, 0)

            self.connect("key-press-event", self._on_key_press)
            self.connect("focus-out-event", self._on_focus_out)
            self.connect("delete-event", self._on_delete_event)
            self.connect("destroy", self._on_destroy)

            self._place()
            if initial_query:
                self.entry.set_text(initial_query)
            else:
                self._populate("")

        @property
        def is_open(self):
            return self._open

        def set_palette(self, new_palette):
            self.palette = dict(new_palette)
            _apply_css_palette(self.palette)
            self.frame.set_palette(self.palette)

        def set_apps(self, new_apps):
            self.all_apps = list(new_apps)
            self._rows_dirty = True
            if self._open:
                self._populate(self.entry.get_text())
                self._rows_dirty = False

        def set_anchor(self, new_anchor):
            target = new_anchor if new_anchor in VALID_ANCHORS else "center"
            prev_bottom_up = self.bottom_up
            self.anchor = target
            new_radii, new_edges, new_bottom_up = frame_geometry_for_anchor(target)
            self.bottom_up = new_bottom_up
            self._width = CENTER_WIDTH if target == "center" else CORNER_WIDTH
            self._height = CENTER_HEIGHT if target == "center" else CORNER_HEIGHT

            self.frame.update_geometry(new_radii, new_edges, new_anchor=target, new_bottom_up=new_bottom_up)
            self.listbox.set_valign(Gtk.Align.END if new_bottom_up else Gtk.Align.START)
            self.empty_label.set_valign(Gtk.Align.END if new_bottom_up else Gtk.Align.START)
            if new_bottom_up:
                self.outer_box.reorder_child(self.scrolled, 0)
                self.outer_box.reorder_child(self.search_box, 1)
            else:
                self.outer_box.reorder_child(self.search_box, 0)
                self.outer_box.reorder_child(self.scrolled, 1)
            if new_bottom_up != prev_bottom_up:
                self._rows_dirty = True

            self.set_default_size(self._width, self._height)
            self.set_size_request(self._width, self._height)
            self.resize(self._width, self._height)
            self._place()
            refresh = getattr(self, "_demiarch_clearance_refresh", None)
            if refresh is not None and self.get_mapped():
                # Report the drawer again at its new corner while it stays open (#384).
                refresh()

        def prewarm_icons(self):
            for app in self.all_apps:
                self._load_icon_pixbuf(app.icon)

        def _guard_placement(self):
            guard = getattr(dg, "PANEL_PLACEMENT_GUARD_SEC", 0.35) if dg is not None else 0.35
            self._placement_guard_until = time.monotonic() + guard

        def _cancel_leave_close(self):
            src = getattr(self, "_leave_close_source", None)
            if src is not None:
                try:
                    GLib.source_remove(src)
                except Exception:
                    pass
                self._leave_close_source = None

        def _on_pointer_enter(self, _widget, event):
            if getattr(event, "detail", None) == Gdk.NotifyType.INFERIOR:
                return False
            self._pointer_inside = True
            self._pointer_entered = True
            self._cancel_leave_close()
            return False

        def _on_pointer_leave(self, _widget, event):
            if getattr(event, "detail", None) == Gdk.NotifyType.INFERIOR:
                return False
            self._pointer_inside = False
            if (self._closing or not self._open or not self._pointer_entered
                    or self.anchor == "center"
                    or bool(self.entry.get_text().strip())
                    or time.monotonic() < self._placement_guard_until):
                return False
            self._cancel_leave_close()
            delay = getattr(dg, "PANEL_LEAVE_CLOSE_MS", 350) if dg is not None else 350
            self._leave_close_source = GLib.timeout_add(delay, self._close_if_pointer_left)
            return False

        def _close_if_pointer_left(self):
            self._leave_close_source = None
            if (self._closing or not self._open or self._pointer_inside
                    or bool(self.entry.get_text().strip())
                    or time.monotonic() < self._placement_guard_until):
                return False
            self.dismiss()
            return False

        def _place(self):
            # Anchored bar launcher (e.g. --anchor southwest) uses the shared floating
            # Hyprland-window panel path (#536) for unified placement, blur, fade & switching.
            if self.anchor != "center" and dg is not None and hasattr(dg, "FloatingPopupPlacer"):
                wm_class = dg.panel_window_class(self.anchor)
                self._panel_class = wm_class
                dg.set_window_class(wm_class)
                if hasattr(dg, "close_other_bar_panel"):
                    dg.close_other_bar_panel("launcher")
                if hasattr(dg, "register_resident_bar_panel"):
                    dismiss = None
                    if self._daemon_mode:
                        dismiss = [sys.executable, os.path.realpath(__file__), "--send", "dismiss"]
                    # Proxy pid in the shared pidfile, so opening another panel hides the
                    # drawer without stopping the resident daemon.
                    dg.register_resident_bar_panel("launcher", dismiss)
                if self._placer is not None:
                    self._placer.stop()
                self._placer = dg.FloatingPopupPlacer(
                    self, self.anchor, wm_class,
                    on_guard=self._guard_placement,
                )
                if not getattr(self, "_leave_signals_connected", False):
                    self.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
                    self.connect("enter-notify-event", self._on_pointer_enter)
                    self.connect("leave-notify-event", self._on_pointer_leave)
                    self._leave_signals_connected = True
                if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
                    return
                # Outside Hyprland the compositor placer cannot move the window.
                display = Gdk.Display.get_default()
                monitor = (display.get_primary_monitor() or display.get_monitor(0)) if display is not None else None
                if monitor is not None:
                    geom = monitor.get_geometry()
                    w, h = self._width, self._height
                    anchor = dg.normalize_panel_anchor(self.anchor)
                    if "west" in anchor:
                        x = geom.x
                    elif "east" in anchor:
                        x = geom.x + max(0, geom.width - w)
                    else:
                        x = geom.x + max(0, (geom.width - w) // 2)
                    if "south" in anchor:
                        y = geom.y + max(0, geom.height - h)
                    elif "north" in anchor:
                        y = geom.y
                    else:
                        y = geom.y + max(0, (geom.height - h) // 2)
                    self.move(x, y)
                return
            if LayerShell is not None and LayerShell.is_supported():
                if not self._layer_shell_initialized:
                    LayerShell.init_for_window(self)
                    LayerShell.set_namespace(self, LAUNCHER_NAMESPACE)
                    LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
                    LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.EXCLUSIVE)
                    self._layer_shell_initialized = True

                all_edges = (
                    LayerShell.Edge.TOP,
                    LayerShell.Edge.BOTTOM,
                    LayerShell.Edge.LEFT,
                    LayerShell.Edge.RIGHT,
                )
                edge_map = {
                    "southwest": (LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT),
                    "southeast": (LayerShell.Edge.BOTTOM, LayerShell.Edge.RIGHT),
                    "northwest": (LayerShell.Edge.TOP, LayerShell.Edge.LEFT),
                    "northeast": (LayerShell.Edge.TOP, LayerShell.Edge.RIGHT),
                    "south": (LayerShell.Edge.BOTTOM,),
                    "north": (LayerShell.Edge.TOP,),
                    "west": (LayerShell.Edge.LEFT,),
                    "east": (LayerShell.Edge.RIGHT,),
                }
                wanted = set(edge_map.get(self.anchor, ()))
                for edge in all_edges:
                    LayerShell.set_anchor(self, edge, edge in wanted)
                    LayerShell.set_margin(self, edge, 0)

                # -1 ignores other surfaces' exclusive zones, so corner anchors sit
                # flush in the screen corner (over the bar), matching CornerPanelWindow.
                LayerShell.set_exclusive_zone(self, -1)

                if dg is not None:
                    monitor, _ = dg._monitor_for_pointer()
                    if monitor is not None:
                        LayerShell.set_monitor(self, monitor)
                return

            # X11 / Xvfb fallback
            self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
            display = Gdk.Display.get_default()
            monitor = display.get_primary_monitor() if display is not None else None
            if monitor is None and display is not None and display.get_n_monitors() > 0:
                monitor = display.get_monitor(0)
            if monitor is None:
                self.set_position(Gtk.WindowPosition.CENTER)
                return
            geom = monitor.get_geometry()
            w, h = self._width, self._height
            if self.anchor == "center":
                x = geom.x + max(0, (geom.width - w) // 2)
                y = geom.y + max(0, (geom.height - h) // 2)
            else:
                if "west" in self.anchor:
                    x = geom.x
                elif "east" in self.anchor:
                    x = geom.x + max(0, geom.width - w)
                else:
                    x = geom.x + max(0, (geom.width - w) // 2)
                if "south" in self.anchor:
                    y = geom.y + max(0, geom.height - h)
                elif "north" in self.anchor:
                    y = geom.y
                else:
                    y = geom.y + max(0, (geom.height - h) // 2)
            self.move(x, y)

        def _scroll_to_anchor_edge(self):
            vadj = self.scrolled.get_vadjustment()
            if vadj is None:
                return False
            if self.bottom_up:
                vadj.set_value(max(0.0, vadj.get_upper() - vadj.get_page_size()))
            else:
                vadj.set_value(0.0)
            return False

        def _reset_selection_and_scroll(self):
            count = len(self.filtered_apps)
            if count > 0:
                target_idx = (count - 1) if self.bottom_up else 0
                target = self.listbox.get_row_at_index(target_idx)
                if target is not None:
                    self.listbox.select_row(target)
            self._scroll_to_anchor_edge()
            GLib.idle_add(self._scroll_to_anchor_edge)

        def _reset_while_hidden(self):
            if self._open:
                return False
            if self.entry.get_text():
                self.entry.set_text("")
                self._rows_dirty = False
            elif self._rows_dirty:
                self._populate("")
                self._rows_dirty = False
            else:
                self._reset_selection_and_scroll()
            return False

        def _cancel_focus_out_timer(self):
            if self._focus_out_source_id is not None:
                try:
                    GLib.source_remove(self._focus_out_source_id)
                except Exception:
                    pass
                self._focus_out_source_id = None

        def present_at(self, new_anchor="center"):
            """Show (or re-anchor) the launcher cleanly at new_anchor."""
            rebuild = getattr(self, "_surface_rebuilder", None)
            if rebuild is not None:
                replacement = rebuild(self, new_anchor)
                if replacement is not None and replacement is not self:
                    replacement.present_at(new_anchor)
                    return
            self._cancel_focus_out_timer()
            self._closing = False
            self._open = True
            self._last_pointer_root = None

            self.set_anchor(new_anchor)
            if self.sort_button is not None:
                self.sort_button.refresh_sort()
                panel_sort = _import_panel_sort()
                if panel_sort is not None:
                    current = self._sort_state(panel_sort)
                    if current != self._sorted_rows_state:
                        self._rows_dirty = True
            if self.entry.get_text():
                self.entry.set_text("")
                self._rows_dirty = False
            elif self._rows_dirty:
                self._populate("")
                self._rows_dirty = False
            else:
                self._reset_selection_and_scroll()

            write_pidfile()
            if self._backdrop is not None:
                self._backdrop.destroy()
                self._backdrop = None
            placer = getattr(self, "_placer", None)
            floating_backdrop = placer is not None
            hidden = bool(floating_backdrop and getattr(placer, "_hidden_for_placement", False))
            if dg is not None:
                if floating_backdrop:
                    self._backdrop = dg._PanelBackdrop(
                        self.dismiss, floating=True, placer=placer, owner=self,
                    )
                else:
                    self._backdrop = dg._PanelBackdrop(self.dismiss)
                if hidden:
                    self._backdrop.show(hidden=True)
                    placer.add_reveal_callback(self._backdrop.reveal)
                else:
                    self._backdrop.show()

            super().show_all()
            if hidden:
                placer._last_trigger = "show"
                placer.schedule(initial=True)
            if LayerShell is None or not LayerShell.is_supported():
                self._place()
            self.present()
            self.entry.grab_focus()
            self.entry.set_position(-1)
            Gdk.flush()

        def show_all(self):
            self._closing = False
            self._open = True
            placer = getattr(self, "_placer", None)
            floating_backdrop = placer is not None
            hidden = bool(floating_backdrop and getattr(placer, "_hidden_for_placement", False))
            if self._backdrop is None and dg is not None:
                if floating_backdrop:
                    self._backdrop = dg._PanelBackdrop(
                        self.dismiss, floating=True, placer=placer, owner=self,
                    )
                else:
                    self._backdrop = dg._PanelBackdrop(self.dismiss)
            if self._backdrop is not None:
                if hidden:
                    self._backdrop.show(hidden=True)
                    placer.add_reveal_callback(self._backdrop.reveal)
                else:
                    self._backdrop.show()
            super().show_all()
            if hidden:
                placer._last_trigger = "show"
                placer.schedule(initial=True)
            self.entry.grab_focus()
            self.entry.set_position(-1)

        def _load_icon_pixbuf(self, icon_name):
            key = icon_name or ""
            if key in self._icon_cache:
                return self._icon_cache[key]
            pixbuf = None
            if key:
                if os.path.isabs(key) and os.path.isfile(key):
                    try:
                        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                            key, ICON_SIZE, ICON_SIZE, True
                        )
                    except GLib.Error:
                        pixbuf = None
                elif self._icon_theme is not None:
                    try:
                        pixbuf = self._icon_theme.load_icon(
                            key, ICON_SIZE, Gtk.IconLookupFlags.FORCE_SIZE
                        )
                    except GLib.Error:
                        pixbuf = None
            if pixbuf is None and self._icon_theme is not None:
                for fallback in ("application-x-executable", "system-run-symbolic"):
                    try:
                        pixbuf = self._icon_theme.load_icon(
                            fallback, ICON_SIZE, Gtk.IconLookupFlags.FORCE_SIZE
                        )
                        break
                    except GLib.Error:
                        continue
            self._icon_cache[key] = pixbuf
            return pixbuf

        def _make_row(self, app):
            row = Gtk.ListBoxRow()
            row.app = app
            row.get_style_context().add_class("launcher-row")

            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            pixbuf = self._load_icon_pixbuf(app.icon)
            if pixbuf is not None:
                img = Gtk.Image.new_from_pixbuf(pixbuf)
            else:
                img = Gtk.Image.new_from_icon_name(
                    "application-x-executable-symbolic", Gtk.IconSize.LARGE_TOOLBAR
                )
            img.set_size_request(ICON_SIZE, ICON_SIZE)
            hbox.pack_start(img, False, False, 0)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            vbox.set_valign(Gtk.Align.CENTER)
            name_lbl = Gtk.Label(label=app.name, xalign=0)
            name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            name_lbl.get_style_context().add_class("app-name")
            vbox.pack_start(name_lbl, False, False, 0)

            subtitle = app.generic_name or app.comment
            if subtitle and subtitle.casefold() != app.name.casefold():
                desc_lbl = Gtk.Label(label=subtitle, xalign=0)
                desc_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                desc_lbl.get_style_context().add_class("app-desc")
                vbox.pack_start(desc_lbl, False, False, 0)

            hbox.pack_start(vbox, True, True, 0)
            event_box = Gtk.EventBox()
            event_box.set_visible_window(False)
            event_box.set_above_child(True)
            event_box.add(hbox)
            event_box.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
            event_box.connect("enter-notify-event", self._on_row_pointer, row)
            event_box.connect("motion-notify-event", self._on_row_pointer, row)
            row.add(event_box)
            # Also catch events directly on the row (and synthetic test emissions).
            row.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
            row.connect("enter-notify-event", self._on_row_pointer, row)
            row.connect("motion-notify-event", self._on_row_pointer, row)
            return row

        def _pointer_coords(self, widget, event):
            rx = round(getattr(event, "x_root", 0.0))
            ry = round(getattr(event, "y_root", 0.0))
            lx = getattr(event, "x", 0.0)
            ly = getattr(event, "y", 0.0)
            if (lx or ly) and widget is not None:
                # Translate into toplevel window coordinates so coordinates stay
                # invariant across scrolled viewport movement and never depend on
                # Wayland x_root/y_root (which can be 0).
                translated = widget.translate_coordinates(
                    self, int(round(lx)), int(round(ly))
                )
                if translated is not None:
                    return (translated[0], translated[1])
                if self.listbox is not None:
                    translated = widget.translate_coordinates(
                        self.listbox, int(round(lx)), int(round(ly))
                    )
                    if translated is not None:
                        return (translated[0], translated[1])
            return (rx, ry)

        def _on_listbox_motion(self, listbox, event):
            # Ignore events that bubbled up from a child row EventBox's input-only
            # GdkWindow: their event.x/event.y are relative to that child EventBox
            # (0..row_height), NOT the ListBox, so get_row_at_y(event.y) would
            # always resolve to row 0.
            ev_win = getattr(event, "window", None)
            lb_win = listbox.get_window()
            if ev_win is not None and lb_win is not None and ev_win != lb_win:
                return False
            coords = self._pointer_coords(listbox, event)
            if coords == self._last_pointer_root:
                return False
            self._last_pointer_root = coords
            row = listbox.get_row_at_y(int(event.y))
            if row is not None and row.get_selectable() and self.listbox.get_selected_row() is not row:
                self.listbox.select_row(row)
            return False

        def _on_row_pointer(self, widget, event, row):
            # Ignore grab/ungrab synthetic crossing events.
            mode = getattr(event, "mode", None)
            if mode in (Gdk.CrossingMode.GRAB, Gdk.CrossingMode.UNGRAB):
                return False
            # When an event originates in the row's child EventBox input-only
            # window and bubbles up to the Gtk.ListBoxRow, skip the duplicate on
            # row so we don't translate EventBox-local coords as row-local coords.
            if widget is row:
                ev_win = getattr(event, "window", None)
                row_win = row.get_window()
                if ev_win is not None and row_win is not None and ev_win != row_win:
                    return False
            # Select the row under the pointer only when the pointer actually
            # moved, so crossing events with unchanged coordinates (layout
            # changes, scrolling) cannot undo keyboard navigation.
            coords = self._pointer_coords(widget, event)
            if coords == self._last_pointer_root:
                return False
            self._last_pointer_root = coords
            if row.get_selectable() and self.listbox.get_selected_row() is not row:
                self.listbox.select_row(row)
            return False

        def _on_sort_changed(self, _mode):
            self._populate(self.entry.get_text())
            self.entry.grab_focus()

        def _sort_state(self, panel_sort):
            mode = self.sort_button.sort_mode
            # Alphabetical order does not depend on usage.
            usage = ()
            if mode != panel_sort.ALPHABETICAL:
                usage = panel_sort.load_usage(panel_sort.PANEL_LAUNCHER)
            return (mode, usage)

        def _populate(self, query):
            for child in self.listbox.get_children():
                self.listbox.remove(child)
            self.filtered_apps = rank_apps(self.all_apps, query)
            # The sort choice orders the full list only; a typed search keeps its ranking (#603).
            if not query.strip() and self.sort_button is not None:
                panel_sort = _import_panel_sort()
                if panel_sort is not None:
                    usage = panel_sort.load_usage(panel_sort.PANEL_LAUNCHER)
                    self._sorted_rows_state = (
                        self.sort_button.sort_mode,
                        () if self.sort_button.sort_mode == panel_sort.ALPHABETICAL else usage,
                    )
                    self.filtered_apps = panel_sort.sort_items(
                        self.filtered_apps,
                        self.sort_button.sort_mode,
                        usage,
                        lambda a: a.desktop_id,
                        lambda a: a.name,
                    )
            ordered = list(reversed(self.filtered_apps)) if self.bottom_up else self.filtered_apps
            for app in ordered:
                row = self._make_row(app)
                self.listbox.add(row)
            self.listbox.show_all()

            total = len(self.all_apps)
            shown = len(self.filtered_apps)
            if query.strip():
                self.count_label.set_text(f"{shown}/{total}")
            else:
                self.count_label.set_text(f"{total} apps")

            self._reset_selection_and_scroll()

        def _scroll_row_into_view(self, row):
            if row is None:
                return
            vadj = self.scrolled.get_vadjustment()
            if vadj is None:
                return
            alloc = row.get_allocation()
            if alloc.height <= 0:
                return
            top = float(alloc.y)
            bottom = top + float(alloc.height)
            cur = vadj.get_value()
            page = vadj.get_page_size()
            if top < cur:
                vadj.set_value(top)
            elif bottom > cur + page:
                vadj.set_value(max(0.0, bottom - page))

        def _move_selection(self, delta):
            count = len(self.filtered_apps)
            if count == 0:
                return
            current = self.listbox.get_selected_row()
            idx = current.get_index() if current is not None else -1
            if delta == 1 and idx == count - 1:
                next_idx = 0
            elif delta == -1 and idx <= 0:
                next_idx = count - 1
            else:
                next_idx = max(0, min(count - 1, idx + delta))
            target = self.listbox.get_row_at_index(next_idx)
            if target is not None:
                self.listbox.select_row(target)
                self._scroll_row_into_view(target)

        def _launch_selected(self):
            row = self.listbox.get_selected_row()
            if row is None or not hasattr(row, "app"):
                return
            app = row.app
            anchor_for_launch = self.anchor
            panel_sort = _import_panel_sort()
            if panel_sort is not None:
                panel_sort.record_use(panel_sort.PANEL_LAUNCHER, app.desktop_id)
            self.dismiss()
            query = self.entry.get_text() if getattr(self, "entry", None) is not None else ""
            try:
                try:
                    self._launch_fn(app, anchor=anchor_for_launch, query=query)
                except TypeError:
                    self._launch_fn(app, anchor=anchor_for_launch)
            except OSError as err:
                print(f"app-launcher: failed to launch {app.name}: {err}", file=sys.stderr)

        def _on_search_changed(self, entry):
            self._populate(entry.get_text())

        def _on_entry_activate(self, _entry):
            self._launch_selected()

        def _on_entry_focus_in(self, *_):
            self.search_box.get_style_context().add_class("focused")
            return False

        def _on_entry_focus_out(self, *_):
            self.search_box.get_style_context().remove_class("focused")
            return False

        def _on_row_activated(self, _listbox, row):
            if row is not None and hasattr(row, "app"):
                self.listbox.select_row(row)
                self._launch_selected()

        def _on_key_press(self, _widget, event):
            if self.sort_button is not None:
                handled = self.sort_button.handle_sort_key(event)
                if handled is not None:
                    return handled
            keyval = event.keyval
            if keyval == Gdk.KEY_Escape:
                self.dismiss()
                return True
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self._launch_selected()
                return True
            if keyval in (Gdk.KEY_Down, Gdk.KEY_Tab):
                self._move_selection(1)
                return True
            if keyval in (Gdk.KEY_Up, Gdk.KEY_ISO_Left_Tab):
                self._move_selection(-1)
                return True
            if keyval == Gdk.KEY_Page_Down:
                self._move_selection(6)
                return True
            if keyval == Gdk.KEY_Page_Up:
                self._move_selection(-6)
                return True
            if keyval == Gdk.KEY_Home and self.filtered_apps:
                idx = (len(self.filtered_apps) - 1) if self.bottom_up else 0
                target = self.listbox.get_row_at_index(idx)
                if target is not None:
                    self.listbox.select_row(target)
                    self._scroll_row_into_view(target)
                return True
            if keyval == Gdk.KEY_End and self.filtered_apps:
                idx = 0 if self.bottom_up else (len(self.filtered_apps) - 1)
                target = self.listbox.get_row_at_index(idx)
                if target is not None:
                    self.listbox.select_row(target)
                    self._scroll_row_into_view(target)
                return True
            # Route printable typing straight to the search entry if focus drifted.
            if not self.entry.has_focus():
                uni = Gdk.keyval_to_unicode(keyval)
                if uni and chr(uni).isprintable():
                    self.entry.grab_focus()
                    self.entry.set_position(-1)
            return False

        def _on_focus_out(self, *_):
            if self._closing or not self._open:
                return False
            # Floating panels close on focus-out (as well as backdrop click & pointer leave).
            if self._placer is not None or LayerShell is None or not LayerShell.is_supported():
                if time.monotonic() >= self._placement_guard_until:
                    self._cancel_focus_out_timer()
                    self._focus_out_source_id = GLib.timeout_add(120, self._close_if_unfocused)
            return False

        def _close_if_unfocused(self):
            self._focus_out_source_id = None
            if not self._closing and self._open and not self.has_toplevel_focus():
                self.dismiss()
            return False

        def _on_delete_event(self, *_):
            if self._daemon_mode:
                self.dismiss()
                return True
            return False

        def dismiss(self):
            self._cancel_leave_close()
            self._cancel_focus_out_timer()
            if getattr(self, "_panel_class", None) and dg is not None and hasattr(dg, "release_resident_bar_panel"):
                dg.release_resident_bar_panel("launcher")
            if self._placer is not None:
                self._placer.stop()
                self._placer = None
            if self._daemon_mode:
                if not self._open and self._closing:
                    clear_pidfile()
                    return
                self._closing = True
                self._open = False
                if self._backdrop is not None:
                    self._backdrop.destroy()
                    self._backdrop = None
                self.hide()
                clear_pidfile()
                Gdk.flush()
                GLib.idle_add(self._reset_while_hidden)
                if self._on_dismiss is not None:
                    self._on_dismiss()
                return
            if self._closing:
                return
            self._closing = True
            self._open = False
            self.close()

        def _on_destroy(self, *_):
            self._closing = True
            self._open = False
            if getattr(self, "_panel_class", None) and dg is not None and hasattr(dg, "release_resident_bar_panel"):
                dg.release_resident_bar_panel("launcher")
            if self._backdrop is not None:
                self._backdrop.destroy()
                self._backdrop = None
            clear_pidfile()
            if not self._daemon_mode and Gtk.main_level() > 0:
                Gtk.main_quit()

    return AppLauncherWindow()


def _write_fifo_reply(path, text):
    """Non-blocking reply to a client FIFO so a vanished caller never blocks the daemon."""
    if not path:
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        os.write(fd, (text + "\n").encode("utf-8"))
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _install_unix_signal(GLib, sig, callback):
    try:
        from gi.repository import GLibUnix

        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sig, callback)
        return
    except (ImportError, AttributeError):
        pass
    if hasattr(GLib, "unix_signal_add"):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, callback)
        return
    signal.signal(sig, lambda *_: GLib.idle_add(callback))


def send_daemon_command(command, sock_path=None, timeout=1.0):
    """Send a single line command to the resident daemon socket and return its reply."""
    target = sock_path or daemon_socket_path()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(target)
        sock.sendall((command.strip() + "\n").encode("utf-8"))
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = sock.recv(1024)
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks).decode("utf-8", "replace").strip()


def dg_token_stale(token):
    dg = _import_demiarch_gtk()
    if dg is None or not hasattr(dg, "panel_close_token_is_stale"):
        return False
    return dg.panel_close_token_is_stale(token)


class LauncherDaemon:
    """Resident pre-warmed GTK3 launcher daemon serving Unix socket + SIGUSR1 IPC."""

    def __init__(self, initial_anchor="center", open_on_start=False, ready_fifo=None):
        self.initial_anchor = initial_anchor if initial_anchor in VALID_ANCHORS else "center"
        self.open_on_start = bool(open_on_start)
        self.ready_fifo = ready_fifo
        self._lock_fh = None
        self._sock = None
        self._sock_watch_id = None
        self._shutting_down = False
        self._colors_path = colors_path()
        self._colors_sig = None
        self._apps_sig = None
        self._icon_cache = {}
        self.window = None

    def _acquire_single_instance(self):
        lock_path = daemon_lockfile()
        self._lock_fh = open(lock_path, "w", encoding="utf-8")
        try:
            fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lock_fh.close()
            self._lock_fh = None
            return False

        sock_path = daemon_socket_path()
        if os.path.exists(sock_path):
            # Probe whether another daemon is actually listening before removing.
            try:
                reply = send_daemon_command("ping", sock_path=sock_path, timeout=0.3)
                if reply == "pong":
                    self._lock_fh.close()
                    self._lock_fh = None
                    return False
            except OSError:
                pass
            try:
                os.unlink(sock_path)
            except OSError:
                pass
        return True

    def _bind_socket(self, GLib):
        sock_path = daemon_socket_path()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(sock_path)
        os.chmod(sock_path, 0o600)
        srv.listen(16)
        srv.setblocking(False)
        self._sock = srv
        self._sock_watch_id = GLib.io_add_watch(
            srv.fileno(), GLib.IO_IN, self._on_socket_accept
        )

    def reload_colors(self, force=False):
        cur_path = colors_path()
        cur_sig = file_signature(cur_path)
        if not force and cur_path == self._colors_path and cur_sig == self._colors_sig:
            return False
        self._colors_path = cur_path
        self._colors_sig = cur_sig
        pal = load_palette(cur_path)
        if self.window is not None:
            self.window.set_palette(pal)
        return True

    def reload_apps(self, force=False):
        cur_sig = apps_dir_signature()
        if not force and cur_sig == self._apps_sig:
            return False
        self._apps_sig = cur_sig
        apps = discover_apps()
        if self.window is not None:
            self.window.set_apps(apps)
        return True

    def _rebuild_window_for_anchor(self, window, anchor):
        """Replace the resident window when its surface type cannot serve anchor.

        The daemon pre-warms its window centred, which makes it a gtk-layer-shell
        surface (namespace demiarch-app-launcher). A layer surface cannot become a
        floating Hyprland window later, so an anchored open (e.g. --anchor southwest)
        on it stayed a centred layer surface. Likewise a window realized as a floating
        panel cannot become a layer surface for a centred open. In both cases build a
        fresh window for the requested anchor before it is realized.
        """
        layer_shell = _import_layer_shell()
        if window is None or layer_shell is None or not layer_shell.is_supported():
            return window
        layer = bool(getattr(window, "_layer_shell_initialized", False))
        if anchor != "center":
            needs_new = layer
        else:
            needs_new = (not layer) and bool(window.get_realized()) and (
                getattr(window, "_placer", None) is not None
                or getattr(window, "_panel_class", None) is not None)
        if not needs_new:
            return window
        apps = list(window.all_apps)
        palette = dict(window.palette)
        if window.is_open:
            window.dismiss()
        window._surface_rebuilder = None
        window.destroy()
        fresh = create_launcher_window(
            anchor=anchor,
            apps=apps,
            palette=palette,
            daemon_mode=True,
            icon_cache=self._icon_cache,
        )
        fresh._surface_rebuilder = self._rebuild_window_for_anchor
        self.window = fresh
        return fresh

    def _open_launcher(self, anchor):
        dg = _import_demiarch_gtk()
        if dg is not None and hasattr(dg, "panel_timing_log"):
            dg.panel_timing_log("launcher", "daemon_receive", anchor=anchor)
        dismiss_other_menus()
        self.reload_colors(force=False)
        self.reload_apps(force=False)
        self.window.present_at(anchor)
        return "opened"

    def handle_command(self, raw_line):
        parts = raw_line.strip().split()
        if not parts:
            return "error empty"
        action = parts[0].lower()
        anchor = parts[1] if len(parts) >= 2 and parts[1] in VALID_ANCHORS else "center"

        if action == "ping":
            return "pong"
        if action == "status":
            if self.window is not None and self.window.is_open:
                return f"open {self.window.anchor}"
            return "closed"
        if action == "info":
            w = self.window
            payload = {
                "open": bool(w is not None and w.is_open),
                "anchor": w.anchor if w is not None else self.initial_anchor,
                "apps": [a.name for a in w.all_apps] if w is not None else [],
                "primary": w.palette.get("primary") if w is not None else None,
                "surface": w.palette.get("surface") if w is not None else None,
                "width": w._width if w is not None else None,
                "height": w._height if w is not None else None,
            }
            return json.dumps(payload)
        if action == "dismiss" or action == "close":
            # "dismiss center" (launcher.sh dismiss) carries an anchor, not a token.
            token = parts[1] if len(parts) >= 2 and parts[1] not in VALID_ANCHORS else None
            token = token or os.environ.get("DEMIARCH_PANEL_TOKEN")
            if token and dg_token_stale(token):
                # Close meant for an earlier open generation: keep the current drawer.
                return "stale"
            if self.window is not None and self.window.is_open:
                self.window.dismiss()
            return "closed"
        if action == "open":
            return self._open_launcher(anchor)
        if action == "toggle":
            if self.window is not None and self.window.is_open:
                self.window.dismiss()
                return "closed"
            return self._open_launcher(anchor)
        if action == "reload":
            self.reload_colors(force=True)
            self.reload_apps(force=True)
            return "ok"
        if action == "quit":
            _Gdk, _GdkPixbuf, GLib, _Gtk, _Pango = _import_gtk()
            GLib.idle_add(self.shutdown)
            return "ok"
        return f"error unknown:{action}"

    def _on_socket_accept(self, _fd, _condition):
        if self._sock is None or self._shutting_down:
            return False
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError as err:
                if err.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    break
                break
            try:
                conn.settimeout(0.5)
                raw = conn.recv(4096).decode("utf-8", "replace")
                reply = self.handle_command(raw)
                conn.sendall((reply + "\n").encode("utf-8"))
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
        return True

    def _on_sigusr1(self):
        cmd_path = daemon_cmdfile()
        try:
            with open(cmd_path, encoding="utf-8") as fh:
                raw = fh.read().strip()
        except OSError:
            return True
        try:
            os.unlink(cmd_path)
        except OSError:
            pass
        if not raw:
            return True
        # Format: "<action> [anchor] [reply_fifo]"
        tokens = raw.split(None, 2)
        reply_fifo = ""
        if len(tokens) == 3:
            cmd_line = f"{tokens[0]} {tokens[1]}"
            reply_fifo = tokens[2]
        elif len(tokens) == 2 and tokens[1].startswith("/"):
            cmd_line = tokens[0]
            reply_fifo = tokens[1]
        else:
            cmd_line = raw
        reply = self.handle_command(cmd_line)
        _write_fifo_reply(reply_fifo, reply)
        return True

    def _on_sigusr2(self):
        self.reload_colors(force=True)
        return True

    def _on_icon_theme_changed(self, *_):
        self._icon_cache.clear()
        if self.window is not None:
            self.window._rows_dirty = True
            if self.window.is_open:
                self.window._populate(self.window.entry.get_text())
                self.window._rows_dirty = False

    def shutdown(self, *_):
        if self._shutting_down:
            return False
        self._shutting_down = True
        _Gdk, _GdkPixbuf, GLib, Gtk, _Pango = _import_gtk()

        if self._sock_watch_id is not None:
            try:
                GLib.source_remove(self._sock_watch_id)
            except Exception:
                pass
            self._sock_watch_id = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self.window is not None:
            try:
                self.window.dismiss()
                self.window.destroy()
            except Exception:
                pass
            self.window = None

        clear_pidfile(launcher_pidfile())
        clear_pidfile(daemon_pidfile())
        for path in (daemon_socket_path(), daemon_cmdfile()):
            try:
                os.unlink(path)
            except OSError:
                pass
        if self._lock_fh is not None:
            try:
                fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_UN)
                self._lock_fh.close()
            except OSError:
                pass
            self._lock_fh = None

        if Gtk.main_level() > 0:
            Gtk.main_quit()
        return False

    def run(self):
        Gdk, _GdkPixbuf, GLib, Gtk, _Pango = _import_gtk()

        if not self._acquire_single_instance():
            # Another daemon is already running; if --open was requested, forward via socket.
            if self.open_on_start:
                try:
                    reply = send_daemon_command(f"open {self.initial_anchor}")
                    _write_fifo_reply(self.ready_fifo, reply)
                except OSError:
                    pass
            else:
                _write_fifo_reply(self.ready_fifo, "ready")
            return 0

        try:
            self._colors_path = colors_path()
            self._colors_sig = file_signature(self._colors_path)
            pal = load_palette(self._colors_path)

            self._apps_sig = apps_dir_signature()
            apps = discover_apps()

            self.window = create_launcher_window(
                anchor=self.initial_anchor,
                apps=apps,
                palette=pal,
                daemon_mode=True,
                icon_cache=self._icon_cache,
            )
            self.window._surface_rebuilder = self._rebuild_window_for_anchor

            theme = Gtk.IconTheme.get_default()
            if theme is not None:
                theme.connect("changed", self._on_icon_theme_changed)

            display = Gdk.Display.get_default()
            if display is not None:
                display.connect("closed", self.shutdown)

            self._bind_socket(GLib)
            write_pidfile(daemon_pidfile())

            # SIGTERM/SIGINT exit promptly even when the main thread is blocked (#561).
            import demiarch_gtk as _dg
            _dg.install_shutdown_signals(on_shutdown=self.shutdown, quit_loop=False)
            _install_unix_signal(GLib, signal.SIGUSR1, self._on_sigusr1)
            _install_unix_signal(GLib, signal.SIGUSR2, self._on_sigusr2)

            if self.open_on_start:
                reply = self._open_launcher(self.initial_anchor)
                _write_fifo_reply(self.ready_fifo, reply)
            else:
                GLib.idle_add(lambda: (self.window.prewarm_icons(), False)[1])
                _write_fifo_reply(self.ready_fifo, "ready")

            Gtk.main()
        finally:
            self.shutdown()
        return 0


def parse_cli_argv(argv):
    """Parse CLI flags for app-launcher.py."""
    anchor, rest = parse_anchor_argv(argv)
    daemon = False
    open_on_start = False
    ready_fifo = None
    send_cmd = None
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok == "--daemon":
            daemon = True
            i += 1
        elif tok == "--open":
            open_on_start = True
            i += 1
        elif tok == "--once":
            daemon = False
            i += 1
        elif tok == "--ready-fifo" and i + 1 < len(rest):
            ready_fifo = rest[i + 1]
            i += 2
        elif tok.startswith("--ready-fifo="):
            ready_fifo = tok.split("=", 1)[1]
            i += 1
        elif tok == "--send":
            send_cmd = " ".join(rest[i + 1 :])
            break
        else:
            i += 1
    return {
        "anchor": anchor,
        "daemon": daemon,
        "open_on_start": open_on_start,
        "ready_fifo": ready_fifo,
        "send_cmd": send_cmd,
    }


def main(argv=None):
    opts = parse_cli_argv(sys.argv[1:] if argv is None else argv)
    if opts["send_cmd"]:
        send_cmd = opts["send_cmd"]
        panel_token = os.environ.get("DEMIARCH_PANEL_TOKEN")
        if panel_token and send_cmd in ("dismiss", "close"):
            # Forward the proxy's generation to the daemon; the daemon has its own environment.
            send_cmd = f"{send_cmd} {panel_token}"
        try:
            print(send_daemon_command(send_cmd))
            return 0
        except OSError as err:
            print(f"app-launcher.py: daemon not reachable ({err})", file=sys.stderr)
            return 1

    try:
        _Gdk, _GdkPixbuf, GLib, Gtk, _Pango = _import_gtk()
    except (ImportError, ValueError) as err:
        print(f"app-launcher.py: GTK3 is not available ({err})", file=sys.stderr)
        return 1

    if opts["daemon"]:
        daemon = LauncherDaemon(
            initial_anchor=opts["anchor"],
            open_on_start=opts["open_on_start"],
            ready_fifo=opts["ready_fifo"],
        )
        return daemon.run()

    write_pidfile()
    win = create_launcher_window(anchor=opts["anchor"])

    def _handle_term(*_):
        GLib.idle_add(win.dismiss)
        return False

    # SIGTERM/SIGINT exit promptly even when the main thread is blocked (#561).
    import demiarch_gtk as _dg
    _dg.install_shutdown_signals(on_shutdown=win.dismiss, quit_loop=True)

    win.show_all()
    try:
        Gtk.main()
    finally:
        clear_pidfile()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
