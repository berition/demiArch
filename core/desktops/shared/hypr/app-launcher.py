#!/usr/bin/env python3
"""Native GTK3 + gtk-layer-shell app launcher for demiArch.

Replaces rofi drun for Super+Space (centered modal) and the bottom-left Apps button
(--anchor southwest). Discovers XDG .desktop applications, filters and ranks them
live as you type, and launches the chosen app with a sanitized environment (stripping
libgtk-layer-shell from LD_PRELOAD so launched apps never inherit layer-shell).
"""

import ctypes
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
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
BORDER_WIDTH = 3.0
OUTER_RING_WIDTH = 3.0
CORNER_BIG = 16.0
CORNER_SMALL = 6.0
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


def runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or "/tmp"


def launcher_pidfile():
    return os.path.join(runtime_dir(), f"demiarch-app-launcher.{os.getuid()}.pid")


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


def launch_app(app, anchor="center", which_fn=None, popen_fn=None, base_env=None):
    """Launch a DesktopApp detached with a sanitized environment."""
    argv = expand_exec_command(app, which_fn=which_fn, env=base_env)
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
    """Return (radii_tuple, visible_edges_dict, bottom_up) for an anchor.

    radii_tuple is (top_left, top_right, bottom_right, bottom_left).
    visible_edges_dict controls which sides draw the 3px black outer ring + gradient border.
    """
    a = anchor if anchor in VALID_ANCHORS else "center"
    bottom_up = a in SOUTH_ANCHORS
    if a == "southwest":
        # Flush to the left screen edge, sitting right above the 44px bottom bar.
        return (
            (0.0, CORNER_BIG, CORNER_SMALL, 0.0),
            {"top": True, "right": True, "bottom": True, "left": False},
            bottom_up,
        )
    if a == "southeast":
        return (
            (CORNER_BIG, 0.0, 0.0, CORNER_SMALL),
            {"top": True, "right": False, "bottom": True, "left": True},
            bottom_up,
        )
    if a == "northwest":
        return (
            (0.0, CORNER_SMALL, CORNER_BIG, 0.0),
            {"top": True, "right": True, "bottom": True, "left": False},
            bottom_up,
        )
    if a == "northeast":
        return (
            (CORNER_SMALL, 0.0, 0.0, CORNER_BIG),
            {"top": True, "right": False, "bottom": True, "left": True},
            bottom_up,
        )
    if a == "south":
        return (
            (CORNER_BIG, CORNER_BIG, CORNER_SMALL, CORNER_SMALL),
            {"top": True, "right": True, "bottom": True, "left": True},
            bottom_up,
        )
    if a == "north":
        return (
            (CORNER_SMALL, CORNER_SMALL, CORNER_BIG, CORNER_BIG),
            {"top": True, "right": True, "bottom": True, "left": True},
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
    """Build GTK3 CSS matching demiarch-bar's matugen theme & typography."""
    return f"""
window.demiarch-launcher {{
  background-color: transparent;
  color: {palette['text']};
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 14px;
}}
.demiarch-launcher .launcher-frame-fallback {{
  background-color: alpha({palette['surface']}, 0.92);
  border: 3px solid {palette['primary']};
  border-radius: 16px;
}}
.demiarch-launcher * {{
  min-height: 0;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-launcher .launcher-search-box {{
  background-color: alpha({palette['container']}, 0.95);
  border: 1px solid alpha({palette['primary']}, 0.35);
  border-radius: 10px;
  padding: 4px 10px;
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
  padding: 5px 6px;
  font-size: 14px;
  font-style: italic;
}}
.demiarch-launcher .launcher-search-icon {{
  color: {palette['primary']};
  padding-right: 4px;
}}
.demiarch-launcher .launcher-count {{
  color: {palette['muted']};
  font-size: 11px;
  padding-left: 8px;
}}
.demiarch-launcher scrolledwindow,
.demiarch-launcher viewport,
.demiarch-launcher list {{
  background-color: transparent;
}}
.demiarch-launcher row.launcher-row {{
  background-color: transparent;
  border-radius: 9px;
  padding: 6px 10px;
  margin: 1px 0;
  transition: background-color 80ms ease;
}}
.demiarch-launcher row.launcher-row:selected,
.demiarch-launcher row.launcher-row:selected:hover {{
  background-color: {palette['primary']};
  background-image: linear-gradient(45deg, {palette['primary']}, {palette['tertiary']});
}}
/* Only the selected row is highlighted; hovering another row never draws a
   second highlight box. Pointer motion selects the row under the pointer. */
.demiarch-launcher row.launcher-row:hover:not(:selected) {{
  background-color: transparent;
  background-image: none;
}}
.demiarch-launcher row.launcher-row .app-name {{
  color: {palette['text']};
  font-size: 14px;
  font-weight: 600;
  font-style: italic;
}}
.demiarch-launcher row.launcher-row .app-desc {{
  color: {palette['muted']};
  font-size: 11.5px;
  font-style: italic;
}}
.demiarch-launcher row.launcher-row:selected .app-name {{
  color: {palette['on_primary']};
}}
.demiarch-launcher row.launcher-row:selected .app-desc {{
  color: {palette['on_tertiary']};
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


def _rounded_rect_path(cr, x, y, w, h, radii):
    """Trace a rounded rectangle path with per-corner radii (tl, tr, br, bl)."""
    tl, tr, br, bl = radii
    max_r = min(w, h) / 2.0
    tl = max(0.0, min(tl, max_r))
    tr = max(0.0, min(tr, max_r))
    br = max(0.0, min(br, max_r))
    bl = max(0.0, min(bl, max_r))

    cr.new_path()
    cr.move_to(x + tl, y)
    cr.line_to(x + w - tr, y)
    if tr > 0:
        cr.arc(x + w - tr, y + tr, tr, -math.pi / 2.0, 0.0)
    cr.line_to(x + w, y + h - br)
    if br > 0:
        cr.arc(x + w - br, y + h - br, br, 0.0, math.pi / 2.0)
    cr.line_to(x + bl, y + h)
    if bl > 0:
        cr.arc(x + bl, y + h - bl, bl, math.pi / 2.0, math.pi)
    cr.line_to(x, y + tl)
    if tl > 0:
        cr.arc(x + tl, y + tl, tl, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _concentric_radii(radii, offset):
    return tuple((r + offset) if r > 0.0 else 0.0 for r in radii)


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


def _import_demiarch_gtk():
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import demiarch_gtk

        return demiarch_gtk
    except ImportError:
        return None


def create_launcher_window(anchor="center", apps=None, palette=None, initial_query=""):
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

    pal = palette if palette is not None else load_palette()
    provider = Gtk.CssProvider()
    provider.load_from_data(build_launcher_css(pal).encode("utf-8"))
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 10
        )

    radii, visible_edges, bottom_up = frame_geometry_for_anchor(anchor)
    width = CENTER_WIDTH if anchor == "center" else CORNER_WIDTH
    height = CENTER_HEIGHT if anchor == "center" else CORNER_HEIGHT

    class LauncherFrame(Gtk.EventBox):
        """Outer frame drawing demiarch-bar's 3px black outer ring + 3px 45deg gradient."""

        def __init__(self):
            super().__init__()
            if cairo is not None:
                self.set_visible_window(False)
                self.set_app_paintable(True)
                self.connect("draw", self._on_draw)
            else:
                self.get_style_context().add_class("launcher-frame-fallback")

        def _on_draw(self, widget, cr):
            alloc = widget.get_allocation()
            w = float(alloc.width)
            h = float(alloc.height)
            if w <= 2 or h <= 2:
                return False

            pad = OUTER_RING_WIDTH + BORDER_WIDTH / 2.0
            inset_l = pad if visible_edges["left"] else 0.0
            inset_r = pad if visible_edges["right"] else 0.0
            inset_t = pad if visible_edges["top"] else 0.0
            inset_b = pad if visible_edges["bottom"] else 0.0

            x = inset_l
            y = inset_t
            bw = max(1.0, w - inset_l - inset_r)
            bh = max(1.0, h - inset_t - inset_b)

            # Translucent surface fill matching demiarch-bar.
            _rounded_rect_path(cr, x, y, bw, bh, radii)
            cr.set_source_rgba(*hex_to_rgba(pal["surface"], 0.90))
            cr.fill()

            # Clip to hide borders on flush screen edges without corner notches.
            cr.save()
            clip_x = (x - pad) if visible_edges["left"] else x
            clip_y = (y - pad) if visible_edges["top"] else y
            clip_r = (x + bw + pad) if visible_edges["right"] else (x + bw)
            clip_b = (y + bh + pad) if visible_edges["bottom"] else (y + bh)
            cr.rectangle(clip_x, clip_y, max(0.0, clip_r - clip_x), max(0.0, clip_b - clip_y))
            cr.clip()

            ext = pad + BORDER_WIDTH + 4.0
            sx = x - (0.0 if visible_edges["left"] else ext)
            sy = y - (0.0 if visible_edges["top"] else ext)
            sw = bw + (0.0 if visible_edges["left"] else ext) + (0.0 if visible_edges["right"] else ext)
            sh = bh + (0.0 if visible_edges["top"] else ext) + (0.0 if visible_edges["bottom"] else ext)

            # 3px black outer ring
            ring_offset = (BORDER_WIDTH / 2.0) + (OUTER_RING_WIDTH / 2.0)
            _rounded_rect_path(
                cr,
                sx - ring_offset,
                sy - ring_offset,
                sw + 2.0 * ring_offset,
                sh + 2.0 * ring_offset,
                _concentric_radii(radii, ring_offset),
            )
            cr.set_source_rgba(0.0, 0.0, 0.0, 1.0)
            cr.set_line_width(OUTER_RING_WIDTH)
            cr.stroke()

            # 3px 45-degree primary -> tertiary gradient border
            grad = cairo.LinearGradient(x, y + bh, x + bw, y)
            grad.add_color_stop_rgba(0.0, *hex_to_rgba(pal["primary"], 0.95))
            grad.add_color_stop_rgba(1.0, *hex_to_rgba(pal["tertiary"], 0.95))
            _rounded_rect_path(cr, sx, sy, sw, sh, radii)
            cr.set_source(grad)
            cr.set_line_width(BORDER_WIDTH)
            cr.stroke()

            cr.restore()
            return False

    class AppLauncherWindow(Gtk.Window):
        def __init__(self):
            super().__init__(title="App Launcher")
            self.anchor = anchor
            self.all_apps = list(apps) if apps is not None else discover_apps()
            self.filtered_apps = []
            self._icon_theme = Gtk.IconTheme.get_default()
            self._icon_cache = {}
            self._backdrop = None
            self._closing = False
            self._launch_fn = launch_app

            self.set_decorated(False)
            self.set_app_paintable(True)
            visual = self.get_screen().get_rgba_visual()
            if visual is not None:
                self.set_visual(visual)
            self.get_style_context().add_class("demiarch-launcher")
            self.set_default_size(width, height)
            self.set_size_request(width, height)

            self.frame = LauncherFrame()
            self.add(self.frame)

            pad = int(OUTER_RING_WIDTH + BORDER_WIDTH)
            outer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            outer_box.set_margin_top(pad + 10 if visible_edges["top"] else 10)
            outer_box.set_margin_bottom(pad + 10 if visible_edges["bottom"] else 10)
            outer_box.set_margin_start(pad + 12 if visible_edges["left"] else 12)
            outer_box.set_margin_end(pad + 12 if visible_edges["right"] else 12)
            self.frame.add(outer_box)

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
            self.listbox.connect("row-activated", self._on_row_activated)
            self.scrolled.add(self.listbox)
            self._last_pointer_root = None

            self.empty_label = Gtk.Label(label="No matching applications")
            self.empty_label.get_style_context().add_class("launcher-empty")
            self.listbox.set_placeholder(self.empty_label)
            self.empty_label.show()

            if bottom_up:
                outer_box.pack_start(self.scrolled, True, True, 0)
                outer_box.pack_start(self.search_box, False, False, 0)
            else:
                outer_box.pack_start(self.search_box, False, False, 0)
                outer_box.pack_start(self.scrolled, True, True, 0)

            self.connect("key-press-event", self._on_key_press)
            self.connect("focus-out-event", self._on_focus_out)
            self.connect("destroy", self._on_destroy)

            self._place()
            if initial_query:
                self.entry.set_text(initial_query)
            else:
                self._populate("")

        def _place(self):
            if LayerShell is not None and LayerShell.is_supported():
                LayerShell.init_for_window(self)
                LayerShell.set_namespace(self, LAUNCHER_NAMESPACE)
                LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
                LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.EXCLUSIVE)

                if self.anchor == "center":
                    LayerShell.set_exclusive_zone(self, -1)
                else:
                    # exclusive_zone = 0 keeps anchored drawers cleanly above/below the 44px bar.
                    LayerShell.set_exclusive_zone(self, 0)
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
                    for edge in edge_map.get(self.anchor, ()):
                        LayerShell.set_anchor(self, edge, True)
                    if self.anchor in ("southwest", "southeast", "south"):
                        LayerShell.set_margin(self, LayerShell.Edge.BOTTOM, 4)
                    elif self.anchor in ("northwest", "northeast", "north"):
                        LayerShell.set_margin(self, LayerShell.Edge.TOP, 4)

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
            if self.anchor == "center":
                x = geom.x + max(0, (geom.width - width) // 2)
                y = geom.y + max(0, (geom.height - height) // 2)
            else:
                if "west" in self.anchor:
                    x = geom.x
                elif "east" in self.anchor:
                    x = geom.x + max(0, geom.width - width)
                else:
                    x = geom.x + max(0, (geom.width - width) // 2)
                if "south" in self.anchor:
                    y = geom.y + max(0, geom.height - BAR_HEIGHT - 4 - height)
                elif "north" in self.anchor:
                    y = geom.y + BAR_HEIGHT + 4
                else:
                    y = geom.y + max(0, (geom.height - height) // 2)
            self.move(x, y)

        def show_all(self):
            if self._backdrop is None and dg is not None:
                self._backdrop = dg._PanelBackdrop(self.dismiss)
            if self._backdrop is not None:
                self._backdrop.show()
            super().show_all()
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
            row.add(hbox)
            row.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
            row.connect("enter-notify-event", self._on_row_pointer, row)
            row.connect("motion-notify-event", self._on_row_pointer, row)
            return row

        def _on_row_pointer(self, _widget, event, row):
            # Select the row under the pointer only when the pointer actually
            # moved, so crossing events with unchanged coordinates (layout
            # changes, scrolling) cannot undo keyboard navigation.
            coords = (round(event.x_root), round(event.y_root))
            if coords == self._last_pointer_root:
                return False
            self._last_pointer_root = coords
            if row.get_selectable() and self.listbox.get_selected_row() is not row:
                self.listbox.select_row(row)
            return False

        def _populate(self, query):
            for child in self.listbox.get_children():
                self.listbox.remove(child)
            self.filtered_apps = rank_apps(self.all_apps, query)
            for app in self.filtered_apps:
                row = self._make_row(app)
                self.listbox.add(row)
            self.listbox.show_all()

            total = len(self.all_apps)
            shown = len(self.filtered_apps)
            if query.strip():
                self.count_label.set_text(f"{shown}/{total}")
            else:
                self.count_label.set_text(f"{total} apps")

            if shown > 0:
                first = self.listbox.get_row_at_index(0)
                if first is not None:
                    self.listbox.select_row(first)
                    self._scroll_row_into_view(first)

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
            self.dismiss()
            try:
                self._launch_fn(app, anchor=self.anchor)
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
            # Route printable typing straight to the search entry if focus drifted.
            if not self.entry.has_focus():
                uni = Gdk.keyval_to_unicode(keyval)
                if uni and chr(uni).isprintable():
                    self.entry.grab_focus()
                    self.entry.set_position(-1)
            return False

        def _on_focus_out(self, *_):
            if self._closing:
                return False
            # On Wayland the backdrop handles outside clicks; this covers X11 fallback.
            if LayerShell is None or not LayerShell.is_supported():
                GLib.timeout_add(120, self._close_if_unfocused)
            return False

        def _close_if_unfocused(self):
            if not self._closing and not self.has_toplevel_focus():
                self.dismiss()
            return False

        def dismiss(self):
            if self._closing:
                return
            self._closing = True
            self.close()

        def _on_destroy(self, *_):
            self._closing = True
            if self._backdrop is not None:
                self._backdrop.destroy()
                self._backdrop = None
            clear_pidfile()
            if Gtk.main_level() > 0:
                Gtk.main_quit()

    return AppLauncherWindow()


def main(argv=None):
    anchor, _rest = parse_anchor_argv(sys.argv[1:] if argv is None else argv)
    try:
        _Gdk, _GdkPixbuf, GLib, Gtk, _Pango = _import_gtk()
    except (ImportError, ValueError) as err:
        print(f"app-launcher.py: GTK3 is not available ({err})", file=sys.stderr)
        return 1

    write_pidfile()
    win = create_launcher_window(anchor=anchor)

    def _handle_term(*_):
        GLib.idle_add(win.dismiss)
        return False

    try:
        from gi.repository import GLibUnix

        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, _handle_term)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _handle_term)
    except (ImportError, AttributeError):
        signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(win.dismiss))
        signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(win.dismiss))

    win.show_all()
    try:
        Gtk.main()
    finally:
        clear_pidfile()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
