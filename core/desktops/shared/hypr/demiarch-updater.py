#!/usr/bin/env python3
"""Native GTK3 updater window for demiArch.

Replaces the bar/desktop terminal updater flow with a themed GTK3 window matching
demiarch_menu.py and app-launcher.py 1:1.

Modes:
  demiarch-updater.py [--anchor CORNER]   Launch the updater UI (single-instance)
  demiarch-updater.py --askpass [PROMPT]  Themed GTK3 SUDO_ASKPASS password prompt
  demiarch-updater.py --dry-run [--json]  Print parsed identity & pending summary, exit 0
  demiarch-updater.py --preview-state STATE
                                          Render initial|running|error|complete for tests
"""

import argparse
import ctypes
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

def preload_gtk_layer_shell():
    """Load libgtk-layer-shell before GTK and libwayland-client are imported."""
    for name in ("libgtk-layer-shell.so.0", "libgtk-layer-shell.so"):
        try:
            ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
            return True
        except OSError:
            continue
    return False


LAYER_SHELL_PRELOADED = False
if os.environ.get("DEMIARCH_NO_GTK") != "1":
    LAYER_SHELL_PRELOADED = preload_gtk_layer_shell()

BAR_HEIGHT = 44
UPDATER_NAMESPACE = "demiarch-updater"
BACKDROP_NAMESPACE = "demiarch-bar-panel-backdrop"
UPDATER_WIDTH = 560

ANCHOR_ALIASES = {
    "": "center",
    "center": "center",
    "centre": "center",
    "top-left": "northwest",
    "top-right": "northeast",
    "bottom-left": "southwest",
    "bottom-right": "southeast",
    "top": "north",
    "bottom": "south",
    "left": "west",
    "right": "east",
    "northwest": "northwest",
    "northeast": "northeast",
    "southwest": "southwest",
    "southeast": "southeast",
    "north": "north",
    "south": "south",
    "west": "west",
    "east": "east",
}

ANCHOR_EDGES = {
    "center": (),
    "northwest": ("top", "left"),
    "northeast": ("top", "right"),
    "southwest": ("bottom", "left"),
    "southeast": ("bottom", "right"),
    "north": ("top",),
    "south": ("bottom",),
    "west": ("left",),
    "east": ("right",),
}

DEFAULT_PALETTE = {
    "surface": "#131318",
    "container": "#1f1f25",
    "text": "#e4e1e9",
    "muted": "#918f9a",
    "primary": "#c1c1ff",
    "tertiary": "#e9b9d3",
    "urgent": "#ffb4ab",
    "warning": "#f9e2af",
}

ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)

UPDATER_CSS = """
window.demiarch-updater-window {{
  background-color: transparent;
  background-image: none;
}}
window.demiarch-updater-window.opaque-fallback {{
  background-color: {surface};
}}
.demiarch-updater-frame {{
  background-color: {surface};
  color: {text};
  border-style: solid;
  border-color: alpha({primary}, 0.55);
  border-width: 2px;
  border-radius: 10px;
  padding: 16px;
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 11pt;
}}
.demiarch-updater-frame.center {{
  border-radius: 10px;
  border-width: 2px;
}}
.demiarch-updater-frame.northwest {{
  border-radius: 0 0 10px 0;
  border-width: 0 2px 2px 0;
}}
.demiarch-updater-frame.northeast {{
  border-radius: 0 0 0 10px;
  border-width: 0 0 2px 2px;
}}
.demiarch-updater-frame.southwest {{
  border-radius: 0 10px 0 0;
  border-width: 2px 2px 0 0;
}}
.demiarch-updater-frame.southeast {{
  border-radius: 10px 0 0 0;
  border-width: 2px 0 0 2px;
}}
.demiarch-updater-frame.north {{
  border-radius: 0 0 10px 10px;
  border-width: 0 2px 2px 2px;
}}
.demiarch-updater-frame.south {{
  border-radius: 10px 10px 0 0;
  border-width: 2px 2px 0 2px;
}}
.demiarch-updater-frame.west {{
  border-radius: 0 10px 10px 0;
  border-width: 2px 2px 2px 0;
}}
.demiarch-updater-frame.east {{
  border-radius: 10px 0 0 10px;
  border-width: 2px 0 2px 2px;
}}
.demiarch-updater-header {{
  padding: 0 2px 10px 2px;
  border-bottom: 1px solid alpha({primary}, 0.22);
  margin-bottom: 12px;
}}
.demiarch-updater-title {{
  color: {primary};
  font-weight: bold;
  font-size: 12.5pt;
}}
.demiarch-updater-subtitle {{
  color: {muted};
  font-size: 9.5pt;
}}
.demiarch-updater-pill {{
  background-color: alpha({primary}, 0.16);
  color: {primary};
  border: 1px solid alpha({primary}, 0.40);
  border-radius: 7px;
  padding: 2px 9px;
  font-size: 9pt;
  font-weight: bold;
}}
.demiarch-updater-pill.error {{
  background-color: alpha({urgent}, 0.18);
  color: {urgent};
  border-color: alpha({urgent}, 0.55);
}}
.demiarch-updater-pill.success {{
  background-color: alpha({primary}, 0.22);
  color: {primary};
  border-color: {primary};
}}
.demiarch-updater-card {{
  background-color: {container};
  border: 1px solid alpha({primary}, 0.24);
  border-radius: 8px;
  padding: 10px 12px;
}}
.demiarch-updater-section-title {{
  color: {primary};
  font-weight: bold;
  font-size: 9.5pt;
  margin-bottom: 4px;
}}
.demiarch-updater-identity-line {{
  color: {text};
  font-size: 10.5pt;
}}
.demiarch-updater-row-label {{
  color: {text};
  font-size: 10pt;
}}
.demiarch-updater-row-detail {{
  color: {muted};
  font-size: 9pt;
}}
.demiarch-updater-count {{
  color: {muted};
  font-size: 9.5pt;
  font-weight: bold;
}}
.demiarch-updater-count.pending {{
  color: {primary};
}}
.demiarch-updater-stage {{
  color: {text};
  font-size: 10.5pt;
  font-weight: bold;
}}
.demiarch-updater-progress trough {{
  background-color: {container};
  border: 1px solid alpha({primary}, 0.24);
  border-radius: 6px;
  min-height: 9px;
}}
.demiarch-updater-progress progress {{
  background-color: {primary};
  border-radius: 6px;
  min-height: 9px;
}}
.demiarch-updater-banner {{
  border-radius: 8px;
  padding: 10px 12px;
  border-width: 1px;
  border-style: solid;
}}
.demiarch-updater-banner.success {{
  background-color: alpha({primary}, 0.14);
  border-color: alpha({primary}, 0.50);
}}
.demiarch-updater-banner.up-to-date {{
  background-color: alpha({primary}, 0.10);
  border-color: alpha({primary}, 0.35);
}}
.demiarch-updater-banner.error {{
  background-color: alpha({urgent}, 0.15);
  border-color: alpha({urgent}, 0.65);
}}
.demiarch-updater-banner-title {{
  font-weight: bold;
  font-size: 11pt;
  color: {primary};
}}
.demiarch-updater-banner.error .demiarch-updater-banner-title {{
  color: {urgent};
}}
.demiarch-updater-banner-body {{
  color: {text};
  font-size: 9.5pt;
}}
.demiarch-updater-log-toggle {{
  background-color: {container};
  background-image: none;
  color: {text};
  border: 1px solid alpha({primary}, 0.28);
  border-radius: 7px;
  padding: 5px 10px;
  font-size: 9.5pt;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-updater-log-toggle:hover {{
  background-color: alpha({primary}, 0.14);
  border-color: alpha({primary}, 0.55);
}}
.demiarch-updater-log-scroll {{
  background-color: #0d0d12;
  border: 1px solid alpha({primary}, 0.28);
  border-radius: 7px;
}}
.demiarch-updater-log,
.demiarch-updater-log text {{
  background-color: #0d0d12;
  color: {text};
  font-family: "Maple Mono NF", "Noto Sans Mono", monospace;
  font-style: normal;
  font-size: 9.5pt;
}}
.demiarch-updater-frame button.demiarch-updater-btn {{
  background-color: {container};
  background-image: none;
  color: {text};
  border: 1px solid alpha({primary}, 0.35);
  border-radius: 7px;
  padding: 7px 16px;
  font-weight: bold;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-updater-frame button.demiarch-updater-btn:hover {{
  background-color: alpha({primary}, 0.18);
  border-color: {primary};
}}
.demiarch-updater-frame button.demiarch-updater-btn.primary {{
  background-color: {primary};
  color: {surface};
  border-color: {primary};
}}
.demiarch-updater-frame button.demiarch-updater-btn.primary:hover {{
  background-color: alpha({primary}, 0.88);
}}
.demiarch-updater-frame button.demiarch-updater-btn.warning {{
  background-color: alpha({warning}, 0.16);
  color: {warning};
  border-color: alpha({warning}, 0.65);
}}
.demiarch-updater-frame button.demiarch-updater-btn.warning:hover {{
  background-color: alpha({warning}, 0.28);
  border-color: {warning};
}}
.demiarch-updater-frame button.demiarch-updater-btn.danger {{
  background-color: alpha({urgent}, 0.16);
  color: {urgent};
  border-color: alpha({urgent}, 0.65);
}}
.demiarch-updater-frame button.demiarch-updater-btn.danger:hover {{
  background-color: alpha({urgent}, 0.28);
  border-color: {urgent};
}}
.demiarch-updater-frame button.demiarch-updater-close {{
  background-color: transparent;
  background-image: none;
  color: {muted};
  border: 1px solid transparent;
  border-radius: 6px;
  padding: 2px 7px;
  min-width: 24px;
  min-height: 24px;
  box-shadow: none;
}}
.demiarch-updater-frame button.demiarch-updater-close:hover {{
  background-color: alpha({primary}, 0.16);
  color: {text};
  border-color: alpha({primary}, 0.35);
}}
.demiarch-updater-entry {{
  background-color: {container};
  color: {text};
  border: 1px solid alpha({primary}, 0.40);
  border-radius: 7px;
  padding: 7px 10px;
  caret-color: {primary};
}}
.demiarch-updater-entry:focus {{
  border-color: {primary};
}}
"""


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def cache_home():
    return os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")


def runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/demiarch-{os.getuid()}"


def load_palette(colors_path=None):
    """Load matugen palette from ~/.config/waybar/colors.css (matching demiarch_menu.py)."""
    palette = dict(DEFAULT_PALETTE)
    path = colors_path or os.path.join(config_home(), "waybar", "colors.css")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return palette
    for m in re.finditer(r"@define-color\s+([a-zA-Z0-9_-]+)\s+([^;]+);", text):
        name, val = m.group(1), m.group(2).strip()
        if name in palette:
            palette[name] = val
    return palette


def parse_state_conf(path=None):
    """Parse KEY=VALUE pairs from /etc/demiarch/state.conf."""
    state_path = path or os.environ.get("DEMIARCH_STATE_FILE") or "/etc/demiarch/state.conf"
    data = {}
    try:
        with open(state_path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                data[k] = v
    except OSError:
        pass
    return data


def parse_updates_cache(path=None):
    """Parse key=value pairs from ~/.cache/demiarch/updates.cache."""
    cache_path = path or os.path.join(cache_home(), "demiarch", "updates.cache")
    data = {}
    try:
        with open(cache_path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.rstrip("\r\n")
                m = re.match(r"^([a-z_]+)=(.*)$", line)
                if m:
                    data[m.group(1)] = m.group(2)
    except OSError:
        pass
    return data


def strip_version_prefix(ver):
    if not ver:
        return ""
    v = str(ver).strip()
    return v[1:] if v.startswith(("v", "V")) else v


def format_update_identity(
    channel,
    installed_version=None,
    available_version=None,
    installed_drift=None,
    available_drift=None,
    chosen_ref=None,
):
    """Format the #173 update identity lines.

    - Stable (main):
        Channel: stable
        Version: X > Y            (no 'v' prefix; or 'Version: X (up to date)' when equal)
    - Staging / branch:
        Channel: staging
        Drift: #installed > #available
    """
    ch = (channel or "main").strip() or "main"
    label = "stable" if ch in ("main", "stable") else ch
    note = ""
    if chosen_ref and not (chosen_ref == ch and ch not in ("main", "stable")):
        note = f" (--ref {chosen_ref} is used for this run)"
    channel_line = f"Channel: {label}{note}"

    is_release_target = (
        label == "stable"
        and not (chosen_ref and not re.match(r"^v?[0-9]+\.[0-9]+", str(chosen_ref)))
    ) or bool(chosen_ref and re.match(r"^v?[0-9]+\.[0-9]+", str(chosen_ref)))

    if is_release_target:
        v_from = strip_version_prefix(installed_version) or "?"
        v_to = strip_version_prefix(available_version) or "?"
        if v_from != "?" and v_to != "?" and v_from == v_to:
            build_line = f"Version: {v_from} (up to date)"
        else:
            build_line = f"Version: {v_from} > {v_to}"
        return channel_line, build_line

    d_from = str(installed_drift).lstrip("#").strip() if installed_drift not in (None, "") else "?"
    d_to = str(available_drift).lstrip("#").strip() if available_drift not in (None, "") else "?"
    if not d_from:
        d_from = "?"
    if not d_to:
        d_to = "?"
    if d_from != "?" and d_to != "?" and d_from == d_to:
        build_line = f"Drift: #{d_from} (up to date)"
    else:
        build_line = f"Drift: #{d_from} > #{d_to}"
    return channel_line, build_line


def _safe_int(val):
    try:
        s = str(val).strip()
        return int(s) if s.isdigit() else 0
    except Exception:
        return 0


def read_installed_version(state=None, toolbox_dir=None):
    st = state if state is not None else parse_state_conf()
    if st.get("DEMIARCH_VERSION"):
        return strip_version_prefix(st["DEMIARCH_VERSION"])
    tb = toolbox_dir or os.environ.get("DEMIARCH_TOOLBOX_DIR") or "/usr/local/lib/demiarch"
    try:
        with open(os.path.join(tb, "VERSION"), encoding="utf-8", errors="replace") as fh:
            return strip_version_prefix(fh.readline().strip())
    except OSError:
        return ""


def summarize_pending_updates(cache, state=None, channel=None):
    """Build structured pending-update rows for demiArch, system (pacman), and AUR."""
    c = cache or {}
    st = state or {}
    ch = (channel or st.get("DEMIARCH_CHANNEL") or "main").strip() or "main"
    pac = _safe_int(c.get("pacman", 0))
    aur = _safe_int(c.get("aur", 0))
    rel = _safe_int(c.get("release", 0))
    rel_state = c.get("release_state", "")
    if not rel_state:
        rel_state = "behind" if rel > 0 else "current"
    rel_tag = strip_version_prefix(c.get("release_tag", ""))
    checked = bool(c.get("checked"))

    if not checked:
        da_value = "Checking…"
        da_detail = "No cached release check yet"
        da_pending = False
    elif ch not in ("main", "stable"):
        da_value = f"Follows {ch}"
        da_detail = "Branch updates applied on run"
        da_pending = True
    elif rel_state == "behind" and rel > 0:
        noun = "release" if rel == 1 else "releases"
        da_value = f"{rel} {noun} behind"
        da_detail = f"Latest stable: {rel_tag}" if rel_tag else "New stable release available"
        da_pending = True
    elif rel_state == "current":
        da_value = "Up to date"
        da_detail = f"Latest stable: {rel_tag}" if rel_tag else "Matches latest release"
        da_pending = False
    elif rel_state == "dev":
        da_value = "Dev build"
        da_detail = f"Latest stable: {rel_tag}" if rel_tag else "Development build"
        da_pending = False
    else:
        da_value = "Unknown"
        da_detail = "Installed version could not be read"
        da_pending = False

    snap = c.get("snapshot") or st.get("DEMIARCH_SNAPSHOT") or ""
    mirrors = c.get("mirrors") or st.get("DEMIARCH_MIRRORS") or ""
    if snap and mirrors == "snapshot":
        sys_value = "Pinned"
        sys_detail = f"ALA snapshot {snap}"
        sys_pending = False
    elif not checked:
        sys_value = "Checking…"
        sys_detail = "Waiting for cache"
        sys_pending = False
    elif pac > 0:
        noun = "package" if pac == 1 else "packages"
        sys_value = f"{pac} {noun}"
        sys_detail = c.get("pacman_list") or "System updates ready"
        sys_pending = True
    else:
        sys_value = "Up to date"
        sys_detail = c.get("pacman_list") or "No pending system packages"
        sys_pending = False

    if not checked:
        aur_value = "Checking…"
        aur_detail = "Waiting for cache"
        aur_pending = False
    elif aur > 0:
        noun = "package" if aur == 1 else "packages"
        aur_value = f"{aur} {noun}"
        aur_detail = c.get("aur_list") or "Vetted AUR updates ready"
        aur_pending = True
    else:
        aur_value = "Up to date"
        aur_detail = "No pending vetted AUR packages"
        aur_pending = False

    return [
        {
            "key": "demiarch",
            "label": "demiArch",
            "value": da_value,
            "detail": da_detail,
            "pending": da_pending,
        },
        {
            "key": "system",
            "label": "System packages",
            "value": sys_value,
            "detail": sys_detail,
            "pending": sys_pending,
        },
        {
            "key": "aur",
            "label": "Vetted AUR",
            "value": aur_value,
            "detail": aur_detail,
            "pending": aur_pending,
        },
    ]


def strip_ansi(text):
    """Strip ANSI escape codes and normalize carriage returns for log display."""
    if not text:
        return ""
    cleaned = ANSI_RE.sub("", text)
    return cleaned.replace("\r\n", "\n").replace("\r", "\n")


def detect_stage(line, current_stage="Preparing update…"):
    """Infer a concise progress stage label from a line of demiarch update output."""
    low = strip_ansi(line).strip().lower()
    if not low:
        return current_stage
    if "sudo" in low and ("password" in low or "auth" in low):
        return "Authenticating…"
    if low.startswith("channel:") or low.startswith("drift:") or low.startswith("version:"):
        return "Checking channel & version…"
    if "snapshot" in low and ("snapper" in low or "taking" in low or "snapshot" == low):
        return "Taking system snapshot…"
    if "fetching" in low or "downloading" in low or "cloning" in low or "toolbox" in low:
        return "Updating demiArch…"
    if "pacman" in low or "synchronizing package databases" in low or "upgrading" in low or "system packages" in low:
        return "Updating system packages…"
    if "aur" in low or "makepkg" in low or "vetted" in low:
        return "Updating AUR packages…"
    if "plugin" in low or "hyprpm" in low:
        return "Updating Hyprland plugins…"
    if "waybar" in low or "demiarch-bar" in low or "bar.sh" in low or "converg" in low or "desktop" in low:
        return "Refreshing desktop & bar…"
    if "done" in low or "updated" in low or "complete" in low:
        return "Finishing up…"
    return current_stage


def detect_up_to_date(log_text, exit_code):
    """Return True if exit_code == 0 and output indicates nothing needed updating."""
    if exit_code != 0:
        return False
    low = strip_ansi(log_text).lower()
    markers = (
        "already up to date",
        "already on the latest",
        "nothing to do",
        "no updates needed",
    )
    has_marker = any(m in low for m in markers)
    applied_markers = (
        "upgrading ",
        "installing ",
        "updated to ",
        "new toolbox installed",
    )
    has_applied = any(m in low for m in applied_markers)
    return has_marker and not has_applied


REBOOT_BANNER_RE = re.compile(r"^#?\s*RESTART REQUIRED\s*#?$")
LOGOUT_BANNER_RE = re.compile(r"^#?\s*LOG OUT AND BACK IN REQUIRED\s*#?$")


def parse_post_update_advice(log_text):
    """Parse exact reboot/logout advice banners emitted by core/tools/update.

    core/tools/update's after_update_prompt() prints boxed banners containing
    'RESTART REQUIRED' when a reboot is needed and 'LOG OUT AND BACK IN REQUIRED'
    when logging out and back in is needed, or 'no restart or log out needed'
    when neither applies.
    """
    needs_reboot = False
    needs_logout = False
    for raw_line in strip_ansi(log_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if REBOOT_BANNER_RE.match(line):
            needs_reboot = True
        elif LOGOUT_BANNER_RE.match(line):
            needs_logout = True
    return {"needs_reboot": needs_reboot, "needs_logout": needs_logout}


def find_demiarch_cmd():
    if os.environ.get("DEMIARCH_COMMAND"):
        return os.environ["DEMIARCH_COMMAND"]
    here = os.path.dirname(os.path.realpath(__file__))
    toolbox_bin = os.path.normpath(os.path.join(here, "..", "..", "..", "bin", "demiarch"))
    if os.access(toolbox_bin, os.X_OK):
        return toolbox_bin
    found = shutil.which("demiarch")
    return found or "/usr/local/bin/demiarch"


def find_updates_sh():
    here = os.path.dirname(os.path.realpath(__file__))
    candidate = os.path.normpath(os.path.join(here, "..", "waybar", "updates.sh"))
    if os.path.isfile(candidate):
        return candidate
    cfg = os.path.join(config_home(), "waybar", "updates.sh")
    return cfg if os.path.isfile(cfg) else None


def create_askpass_wrapper(script_path=None, env=None):
    """Create a private 0700 executable SUDO_ASKPASS wrapper preserving display env vars.

    sudo's env_reset can strip WAYLAND_DISPLAY/DISPLAY before invoking SUDO_ASKPASS, so
    we bake the non-secret display environment variables into a private 0700 wrapper
    that execs this script in --askpass mode. Passwords are never logged or written to disk.
    """
    target = os.path.realpath(script_path or __file__)
    src_env = env if env is not None else os.environ
    tmp_dir = tempfile.mkdtemp(prefix="demiarch-askpass-")
    os.chmod(tmp_dir, 0o700)
    wrapper_path = os.path.join(tmp_dir, "askpass.sh")

    lines = ["#!/usr/bin/env bash", "set -euo pipefail"]
    for key in (
        "WAYLAND_DISPLAY",
        "DISPLAY",
        "XDG_RUNTIME_DIR",
        "XDG_CONFIG_HOME",
        "HOME",
        "DBUS_SESSION_BUS_ADDRESS",
    ):
        val = src_env.get(key)
        if val:
            lines.append(f"export {key}={shlex.quote(val)}")
    py = shlex.quote(sys.executable or "python3")
    lines.append(f'exec {py} {shlex.quote(target)} --askpass "$@"')

    with open(wrapper_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(wrapper_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    return wrapper_path


def cleanup_askpass_wrapper(wrapper_path):
    if not wrapper_path:
        return
    try:
        parent = os.path.dirname(wrapper_path)
        if os.path.exists(wrapper_path):
            os.unlink(wrapper_path)
        if parent and os.path.basename(parent).startswith("demiarch-askpass-"):
            os.rmdir(parent)
    except OSError:
        pass


def fetch_github_drift_async(repo_url, installed_commit, branch):
    """Best-effort lightweight GitHub commit count lookup for staging drift (#173)."""
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", repo_url or "")
    slug = m.group(1) if m else "berition/demiArch"

    def _count(sha_or_ref):
        if not sha_or_ref:
            return None
        url = f"https://api.github.com/repos/{slug}/commits?sha={sha_or_ref}&per_page=1"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "demiarch-updater",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                link = resp.headers.get("Link") or ""
                lm = re.search(r'[?&]page=(\d+)>;\s*rel="last"', link)
                if lm:
                    return lm.group(1)
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(body, list):
                    return str(len(body))
        except (OSError, urllib.error.URLError, ValueError):
            return None
        return None

    return _count(installed_commit), _count(branch)


def collect_initial_status(state_path=None, cache_path=None, toolbox_dir=None):
    """Collect local/cached identity and pending summary without blocking on the network."""
    state = parse_state_conf(state_path)
    cache = parse_updates_cache(cache_path)
    channel = state.get("DEMIARCH_CHANNEL") or "main"
    chosen_ref = state.get("DEMIARCH_REF") or None
    if chosen_ref in ("main", channel):
        chosen_ref = None
    installed_ver = read_installed_version(state, toolbox_dir)
    avail_ver = strip_version_prefix(cache.get("release_tag", "")) or installed_ver
    installed_drift = state.get("DEMIARCH_DRIFT") or state.get("DEMIARCH_BUILD") or None
    avail_drift = cache.get("staging_drift") or None
    ch_line, build_line = format_update_identity(
        channel=channel,
        installed_version=installed_ver,
        available_version=avail_ver,
        installed_drift=installed_drift,
        available_drift=avail_drift,
        chosen_ref=chosen_ref,
    )
    rows = summarize_pending_updates(cache, state=state, channel=channel)
    return {
        "channel": channel,
        "channel_line": ch_line,
        "build_line": build_line,
        "rows": rows,
        "state": state,
        "cache": cache,
    }


def normalize_anchor(value):
    """Normalize --anchor / --corner names; unknown values fall back safely to center."""
    if value is None:
        return "center"
    key = str(value).strip().lower()
    if key in ANCHOR_ALIASES:
        return ANCHOR_ALIASES[key]
    print(f"demiarch-updater: unknown anchor '{value}', opening centered", file=sys.stderr)
    return "center"


def compute_max_window_height(monitor_height, bar_height=BAR_HEIGHT):
    """Return a safe max window height that fits between bars without clipping off-screen."""
    mh = max(320, int(monitor_height))
    bh = max(0, int(bar_height))
    return max(240, mh - (2 * bh) - 16)


def compute_clamped_log_height(max_window_height, preferred=220):
    """Clamp the collapsible log ScrolledWindow height so expanded logs never clip."""
    chrome_reserve = 340
    avail = max(100, int(max_window_height) - chrome_reserve)
    return max(100, min(int(preferred), avail))


def compute_anchor_placement(anchor, width, height, bar_height=BAR_HEIGHT, monitor_geom=None):
    """Pure placement math for layer-shell edges, margins, and fallback (x, y).

    On Wayland gtk-layer-shell, anchored corner panels use exclusive_zone = -1
    with 0px margins on Layer.OVERLAY so they sit flush in the screen corner
    over the bar/tray — matching CornerPanelWindow (demiarch_gtk.py) and
    calendar-panel.py 1:1. In non-layer-shell fallback mode (e.g. X11/Xvfb),
    fallback_x/fallback_y sit flush at the monitor corner while max_height
    stays capped at monitor_height - bar_height so the opposite bar stays clear.
    """
    norm = normalize_anchor(anchor)
    edges = list(ANCHOR_EDGES[norm])
    layer_margins = {"top": 0, "bottom": 0, "left": 0, "right": 0}

    if monitor_geom is None:
        mx, my, mw, mh = 0, 0, 1920, 1080
    elif isinstance(monitor_geom, dict):
        mx = int(monitor_geom.get("x", 0))
        my = int(monitor_geom.get("y", 0))
        mw = int(monitor_geom.get("width", 1920))
        mh = int(monitor_geom.get("height", 1080))
    else:
        mx, my, mw, mh = (int(v) for v in monitor_geom)

    bh = max(0, int(bar_height))
    max_width = max(320, mw - 16)
    max_height = compute_max_window_height(mh, bh)
    w = min(max(1, int(width)), max_width)
    h = min(max(1, int(height)), max_height)

    if norm == "center":
        x = mx + max(0, (mw - w) // 2)
        y = my + max(0, (mh - h) // 2)
    else:
        if "left" in edges:
            x = mx
        elif "right" in edges:
            x = mx + max(0, mw - w)
        else:
            x = mx + max(0, (mw - w) // 2)

        if "top" in edges:
            y = my
        elif "bottom" in edges:
            y = my + max(0, mh - h)
        else:
            y = my + max(0, (mh - h) // 2)

    return {
        "anchor": norm,
        "edges": edges,
        "margins": layer_margins,
        "exclusive_zone": -1,
        "fallback_x": x,
        "fallback_y": y,
        "max_width": max_width,
        "max_height": max_height,
        "clamped_width": w,
        "clamped_height": h,
        "log_height": compute_clamped_log_height(max_height),
    }


def _import_gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

    return Gdk, GLib, Gtk, Pango


def _import_layer_shell():
    import gi

    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell

        return GtkLayerShell
    except (ImportError, ValueError):
        return None


def _monitor_for_pointer(Gdk):
    display = Gdk.Display.get_default()
    if display is None:
        return None
    seat = display.get_default_seat()
    pointer = seat.get_pointer() if seat is not None else None
    if pointer is not None:
        _screen, x, y = pointer.get_position()
        monitor = display.get_monitor_at_point(x, y)
        if monitor is not None:
            return monitor
    return display.get_primary_monitor() or display.get_monitor(0)


def _apply_css(Gdk, Gtk, palette):
    provider = Gtk.CssProvider()
    provider.load_from_data(UPDATER_CSS.format(**palette).encode("utf-8"))
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


def _setup_rgba_window(win, Gdk):
    win.set_app_paintable(True)
    screen = win.get_screen()
    visual = screen.get_rgba_visual() if screen is not None else None
    if visual is not None:
        win.set_visual(visual)
    if visual is None or not screen.is_composited():
        win.get_style_context().add_class("opaque-fallback")


def _import_demiarch_gtk():
    try:
        import demiarch_gtk
        return demiarch_gtk
    except Exception:
        return None


def _hide_bar_button_overlay(owner):
    dg = _import_demiarch_gtk()
    if dg is not None:
        dg.hide_bar_button_overlay(owner)


class _UpdaterBackdrop:
    """Fullscreen transparent layer-shell click catcher matching demiarch_gtk._PanelBackdrop.

    Uses BACKDROP_NAMESPACE ('demiarch-bar-panel-backdrop') on Layer.TOP with
    exclusive_zone = -1 so rules.lua applies the exact same blur + dim_around
    effect as the other corner panels and outside clicks dismiss the panel.
    """

    def __init__(self, on_click, Gdk, Gtk, LayerShell=None):
        self.on_click = on_click
        self.windows = []
        ls = LayerShell if LayerShell is not None else _import_layer_shell()
        display = Gdk.Display.get_default() if Gdk is not None else None
        if ls is None or display is None or not ls.is_supported():
            return
        for index in range(display.get_n_monitors()):
            window = Gtk.Window()
            window.set_app_paintable(True)
            visual = window.get_screen().get_rgba_visual()
            if visual is not None:
                window.set_visual(visual)
            ls.init_for_window(window)
            ls.set_namespace(window, BACKDROP_NAMESPACE)
            ls.set_layer(window, ls.Layer.TOP)
            ls.set_exclusive_zone(window, -1)
            ls.set_keyboard_mode(window, ls.KeyboardMode.NONE)
            for edge in (
                ls.Edge.TOP,
                ls.Edge.BOTTOM,
                ls.Edge.LEFT,
                ls.Edge.RIGHT,
            ):
                ls.set_anchor(window, edge, True)
            monitor = display.get_monitor(index)
            if monitor is not None:
                ls.set_monitor(window, monitor)
            window.add(Gtk.DrawingArea())
            window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            window.connect("button-press-event", self._clicked)
            window.connect("delete-event", lambda *_: True)
            self.windows.append(window)

    def _clicked(self, *_args):
        self.on_click()
        return True

    def show(self):
        for window in self.windows:
            window.show_all()

    def hide(self):
        for window in self.windows:
            window.hide()

    def destroy(self):
        for window in self.windows:
            window.destroy()
        self.windows = []


def run_askpass_dialog(prompt_text=None):
    """Run a themed GTK3 SUDO_ASKPASS password dialog. Prints password to stdout on OK."""
    Gdk, GLib, Gtk, _ = _import_gtk()
    GLib.set_prgname("demiarch-updater-askpass")
    palette = load_palette()
    _apply_css(Gdk, Gtk, palette)

    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_title("demiArch Authentication")
    win.set_wmclass("demiarch-updater-askpass", "demiarch-updater-askpass")
    win.set_decorated(False)
    win.set_resizable(False)
    win.set_position(Gtk.WindowPosition.CENTER)
    win.set_keep_above(True)
    win.set_default_size(400, -1)
    win.get_style_context().add_class("demiarch-updater-window")
    _setup_rgba_window(win, Gdk)

    frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    frame.get_style_context().add_class("demiarch-updater-frame")
    win.add(frame)

    header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    header.get_style_context().add_class("demiarch-updater-header")
    icon = Gtk.Image.new_from_icon_name("dialog-password", Gtk.IconSize.LARGE_TOOLBAR)
    title = Gtk.Label(label="Authentication required")
    title.set_xalign(0.0)
    title.get_style_context().add_class("demiarch-updater-title")
    header.pack_start(icon, False, False, 0)
    header.pack_start(title, True, True, 0)
    frame.pack_start(header, False, False, 0)

    msg = Gtk.Label(
        label=(prompt_text or "Enter your password to run demiArch update:").strip()
    )
    msg.set_xalign(0.0)
    msg.set_line_wrap(True)
    msg.set_max_width_chars(46)
    msg.get_style_context().add_class("demiarch-updater-row-label")
    frame.pack_start(msg, False, False, 0)

    entry = Gtk.Entry()
    entry.set_visibility(False)
    entry.set_invisible_char("•")
    entry.set_placeholder_text("Password")
    entry.get_style_context().add_class("demiarch-updater-entry")
    frame.pack_start(entry, False, False, 0)

    actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    actions.set_halign(Gtk.Align.END)
    actions.set_margin_top(6)
    btn_cancel = Gtk.Button(label="Cancel")
    btn_cancel.get_style_context().add_class("demiarch-updater-btn")
    btn_ok = Gtk.Button(label="Authenticate")
    btn_ok.get_style_context().add_class("demiarch-updater-btn")
    btn_ok.get_style_context().add_class("primary")
    actions.pack_start(btn_cancel, False, False, 0)
    actions.pack_start(btn_ok, False, False, 0)
    frame.pack_start(actions, False, False, 0)

    result = {"ok": False, "password": ""}

    def _submit(*_args):
        result["password"] = entry.get_text()
        result["ok"] = True
        entry.set_text("")
        Gtk.main_quit()

    def _cancel(*_args):
        result["ok"] = False
        result["password"] = ""
        entry.set_text("")
        Gtk.main_quit()

    def _on_key(_w, event):
        if event.keyval == Gdk.KEY_Escape:
            _cancel()
            return True
        return False

    entry.connect("activate", _submit)
    btn_ok.connect("clicked", _submit)
    btn_cancel.connect("clicked", _cancel)
    win.connect("key-press-event", _on_key)
    win.connect("delete-event", lambda *_: (_cancel(), False)[1])

    win.show_all()
    entry.grab_focus()
    Gtk.main()

    if result["ok"]:
        sys.stdout.write(result["password"] + "\n")
        sys.stdout.flush()
        result["password"] = ""
        return 0
    return 1


def _try_focus_existing(sock_path):
    if not os.path.exists(sock_path):
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.4)
    try:
        sock.connect(sock_path)
        sock.sendall(b"present\n")
        resp = sock.recv(64)
        return resp.startswith(b"ok")
    except OSError:
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        return False
    finally:
        sock.close()


class UpdaterWindow:
    """Native GTK3 updater window with initial, running, and completion views."""

    def __init__(self, preview_state=None, update_cmd=None, refresh_cmd=None,
                 logout_cmd=None, reboot_cmd=None, status_data=None, anchor="center"):
        self.Gdk, self.GLib, self.Gtk, self.Pango = _import_gtk()
        self.GLib.set_prgname("demiarch-updater")
        self.palette = load_palette()
        _apply_css(self.Gdk, self.Gtk, self.palette)

        self.anchor = normalize_anchor(anchor)
        self._using_layer_shell = False
        self._placed = False
        self._backdrop = None
        self.hold_open = False
        self._focus_out_source = None
        self._closed = False
        self.needs_logout = False
        self.needs_reboot = False
        self.preview_state = preview_state
        self.update_cmd = update_cmd or [find_demiarch_cmd(), "update", "--yes"]
        updates_sh = find_updates_sh()
        self.refresh_cmd = refresh_cmd or ([updates_sh, "refresh"] if updates_sh else None)
        self.logout_cmd = logout_cmd or ["hyprctl", "dispatch", "hl.dsp.exit()"]
        self.reboot_cmd = reboot_cmd or ["systemctl", "reboot"]

        self.state = "initial"
        self.proc = None
        self.askpass_wrapper = None
        self.pulse_source = None
        self.log_expanded = False
        self.full_log_chunks = []
        self.current_stage = "Preparing update…"
        self.sock = None
        self.sock_path = None
        self.sock_watch = None

        self.status_data = status_data or collect_initial_status()

        Gtk = self.Gtk
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_title("demiArch Updater")
        self.win.set_wmclass("demiarch-updater", "demiarch-updater")
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        if self.anchor == "center":
            self.win.set_position(Gtk.WindowPosition.CENTER)
        self.win.set_default_size(UPDATER_WIDTH, -1)
        self.win.get_style_context().add_class("demiarch-updater-window")
        _setup_rgba_window(self.win, self.Gdk)

        self.frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.frame.get_style_context().add_class("demiarch-updater-frame")
        self.frame.get_style_context().add_class(self.anchor)
        self.frame.set_size_request(UPDATER_WIDTH, -1)
        self.win.add(self.frame)

        self._build_header()
        self._build_stack()

        self.win.connect("delete-event", self._on_delete)
        self.win.connect("key-press-event", self._on_key_press)
        self.win.connect("focus-out-event", self._on_focus_out)
        self.win.connect("destroy", self._on_win_destroy)

        if self.preview_state:
            self._apply_preview_state(self.preview_state)
        else:
            self._bind_single_instance_socket()
            self._populate_initial_status(self.status_data)
            self._kickoff_async_drift_check()

    def _build_header(self):
        Gtk = self.Gtk
        ev = Gtk.EventBox()
        ev.set_visible_window(False)
        ev.connect("button-press-event", self._on_header_drag)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.get_style_context().add_class("demiarch-updater-header")

        icon = Gtk.Image.new_from_icon_name("system-software-update", Gtk.IconSize.LARGE_TOOLBAR)
        header.pack_start(icon, False, False, 0)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.title_label = Gtk.Label(label="demiArch Updater")
        self.title_label.set_xalign(0.0)
        self.title_label.get_style_context().add_class("demiarch-updater-title")
        self.subtitle_label = Gtk.Label(label="Review pending updates before applying")
        self.subtitle_label.set_xalign(0.0)
        self.subtitle_label.get_style_context().add_class("demiarch-updater-subtitle")
        title_box.pack_start(self.title_label, False, False, 0)
        title_box.pack_start(self.subtitle_label, False, False, 0)
        header.pack_start(title_box, True, True, 0)

        self.status_pill = Gtk.Label(label="Ready")
        self.status_pill.set_valign(Gtk.Align.CENTER)
        self.status_pill.get_style_context().add_class("demiarch-updater-pill")
        header.pack_start(self.status_pill, False, False, 0)

        self.close_x_btn = Gtk.Button(label="×")
        self.close_x_btn.set_valign(Gtk.Align.CENTER)
        self.close_x_btn.set_tooltip_text("Close")
        self.close_x_btn.get_style_context().add_class("demiarch-updater-close")
        self.close_x_btn.connect("clicked", lambda *_: self.request_close())
        header.pack_start(self.close_x_btn, False, False, 0)

        ev.add(header)
        self.frame.pack_start(ev, False, False, 0)

    def _build_stack(self):
        Gtk = self.Gtk
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.stack.set_vhomogeneous(False)
        self.frame.pack_start(self.stack, True, True, 0)

        self._build_initial_view()
        self._build_active_view()

    def _build_initial_view(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        # Identity card (#173)
        id_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        id_card.get_style_context().add_class("demiarch-updater-card")
        id_hdr = Gtk.Label(label="Target Build")
        id_hdr.set_xalign(0.0)
        id_hdr.get_style_context().add_class("demiarch-updater-section-title")
        self.channel_label = Gtk.Label(label="Channel: stable")
        self.channel_label.set_xalign(0.0)
        self.channel_label.get_style_context().add_class("demiarch-updater-identity-line")
        self.build_label = Gtk.Label(label="Version: ? > ?")
        self.build_label.set_xalign(0.0)
        self.build_label.get_style_context().add_class("demiarch-updater-identity-line")
        id_card.pack_start(id_hdr, False, False, 0)
        id_card.pack_start(self.channel_label, False, False, 0)
        id_card.pack_start(self.build_label, False, False, 0)
        box.pack_start(id_card, False, False, 0)

        # Pending summary card
        sum_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sum_card.get_style_context().add_class("demiarch-updater-card")
        sum_hdr = Gtk.Label(label="Pending Updates")
        sum_hdr.set_xalign(0.0)
        sum_hdr.get_style_context().add_class("demiarch-updater-section-title")
        sum_card.pack_start(sum_hdr, False, False, 0)

        self.summary_rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        sum_card.pack_start(self.summary_rows_box, False, False, 0)
        box.pack_start(sum_card, False, False, 0)

        # Actions: Cancel & Update
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        actions.set_halign(Gtk.Align.END)
        actions.set_margin_top(4)

        self.cancel_btn = Gtk.Button(label="Cancel")
        self.cancel_btn.get_style_context().add_class("demiarch-updater-btn")
        self.cancel_btn.connect("clicked", lambda *_: self.request_close())

        self.update_btn = Gtk.Button(label="Update")
        self.update_btn.get_style_context().add_class("demiarch-updater-btn")
        self.update_btn.get_style_context().add_class("primary")
        self.update_btn.connect("clicked", lambda *_: self.start_update())

        actions.pack_start(self.cancel_btn, False, False, 0)
        actions.pack_start(self.update_btn, False, False, 0)
        box.pack_start(actions, False, False, 0)

        self.stack.add_named(box, "initial")

    def _build_active_view(self):
        """Shared container for running + completion views (with collapsible log)."""
        Gtk = self.Gtk
        Pango = self.Pango
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        # Running progress container
        self.progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.progress_box.get_style_context().add_class("demiarch-updater-card")
        self.stage_label = Gtk.Label(label="Preparing update…")
        self.stage_label.set_xalign(0.0)
        self.stage_label.get_style_context().add_class("demiarch-updater-stage")
        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.get_style_context().add_class("demiarch-updater-progress")
        self.progress_box.pack_start(self.stage_label, False, False, 0)
        self.progress_box.pack_start(self.progress_bar, False, False, 0)
        box.pack_start(self.progress_box, False, False, 0)

        # Completion status banner (hidden while running)
        self.banner_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.banner_box.get_style_context().add_class("demiarch-updater-banner")
        self.banner_title = Gtk.Label(label="")
        self.banner_title.set_xalign(0.0)
        self.banner_title.get_style_context().add_class("demiarch-updater-banner-title")
        self.banner_body = Gtk.Label(label="")
        self.banner_body.set_xalign(0.0)
        self.banner_body.set_line_wrap(True)
        self.banner_body.set_max_width_chars(62)
        self.banner_body.get_style_context().add_class("demiarch-updater-banner-body")
        self.banner_box.pack_start(self.banner_title, False, False, 0)
        self.banner_box.pack_start(self.banner_body, False, False, 0)
        box.pack_start(self.banner_box, False, False, 0)

        # Collapsible log toggle + scrolled TextView
        self.log_toggle_btn = Gtk.Button(label="▸ Show output log")
        self.log_toggle_btn.set_halign(Gtk.Align.START)
        self.log_toggle_btn.get_style_context().add_class("demiarch-updater-log-toggle")
        self.log_toggle_btn.connect("clicked", lambda *_: self.set_log_expanded(not self.log_expanded))
        box.pack_start(self.log_toggle_btn, False, False, 0)

        self.log_scroll = Gtk.ScrolledWindow()
        self.log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.log_scroll.set_size_request(-1, 220)
        self.log_scroll.get_style_context().add_class("demiarch-updater-log-scroll")

        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_left_margin(8)
        self.log_view.set_right_margin(8)
        self.log_view.set_top_margin(6)
        self.log_view.set_bottom_margin(6)
        self.log_view.get_style_context().add_class("demiarch-updater-log")
        self.log_buffer = self.log_view.get_buffer()
        self.log_scroll.add(self.log_view)
        box.pack_start(self.log_scroll, True, True, 0)

        # Inline action feedback label (e.g. if hyprctl/systemctl reports an error)
        self.action_feedback = Gtk.Label(label="")
        self.action_feedback.set_xalign(0.0)
        self.action_feedback.set_line_wrap(True)
        self.action_feedback.get_style_context().add_class("demiarch-updater-row-detail")
        box.pack_start(self.action_feedback, False, False, 0)

        # Completion actions (Close / Log out / Reboot)
        self.completion_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.completion_actions.set_halign(Gtk.Align.END)
        self.completion_actions.set_margin_top(4)

        self.close_btn = Gtk.Button(label="Close")
        self.close_btn.get_style_context().add_class("demiarch-updater-btn")
        self.close_btn.connect("clicked", lambda *_: self.request_close())

        self.logout_btn = Gtk.Button(label="Log out")
        self.logout_btn.get_style_context().add_class("demiarch-updater-btn")
        self.logout_btn.get_style_context().add_class("warning")
        self.logout_btn.set_no_show_all(True)
        self.logout_btn.set_visible(False)
        self.logout_btn.connect("clicked", lambda *_: self.trigger_logout())

        self.reboot_btn = Gtk.Button(label="Reboot")
        self.reboot_btn.get_style_context().add_class("demiarch-updater-btn")
        self.reboot_btn.get_style_context().add_class("danger")
        self.reboot_btn.set_no_show_all(True)
        self.reboot_btn.set_visible(False)
        self.reboot_btn.connect("clicked", lambda *_: self.trigger_reboot())

        self.completion_actions.pack_start(self.close_btn, False, False, 0)
        self.completion_actions.pack_start(self.logout_btn, False, False, 0)
        self.completion_actions.pack_start(self.reboot_btn, False, False, 0)
        box.pack_start(self.completion_actions, False, False, 0)

        self.stack.add_named(box, "active")

    def _populate_initial_status(self, data):
        Gtk = self.Gtk
        Pango = self.Pango
        self.channel_label.set_text(data["channel_line"])
        self.build_label.set_text(data["build_line"])

        for child in list(self.summary_rows_box.get_children()):
            self.summary_rows_box.remove(child)

        for row in data["rows"]:
            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            lbl = Gtk.Label(label=row["label"])
            lbl.set_xalign(0.0)
            lbl.get_style_context().add_class("demiarch-updater-row-label")
            det = Gtk.Label(label=row["detail"])
            det.set_xalign(0.0)
            det.set_ellipsize(Pango.EllipsizeMode.END)
            det.set_max_width_chars(44)
            det.get_style_context().add_class("demiarch-updater-row-detail")
            left.pack_start(lbl, False, False, 0)
            left.pack_start(det, False, False, 0)

            val = Gtk.Label(label=row["value"])
            val.set_valign(Gtk.Align.CENTER)
            val.get_style_context().add_class("demiarch-updater-count")
            if row.get("pending"):
                val.get_style_context().add_class("pending")

            hbox.pack_start(left, True, True, 0)
            hbox.pack_end(val, False, False, 0)
            self.summary_rows_box.pack_start(hbox, False, False, 0)

        self.summary_rows_box.show_all()

    def _kickoff_async_drift_check(self):
        st = self.status_data.get("state") or {}
        ch = self.status_data.get("channel") or "main"
        if ch in ("main", "stable"):
            return
        if "?" not in self.status_data.get("build_line", ""):
            return

        def _worker():
            d_from, d_to = fetch_github_drift_async(
                st.get("DEMIARCH_REPO"),
                st.get("DEMIARCH_COMMIT"),
                ch,
            )
            if d_from or d_to:
                ch_line, build_line = format_update_identity(
                    channel=ch,
                    installed_drift=d_from,
                    available_drift=d_to,
                )
                self.GLib.idle_add(self._update_identity_labels, ch_line, build_line)

        threading.Thread(target=_worker, daemon=True).start()

    def _update_identity_labels(self, ch_line, build_line):
        if self.state == "initial":
            self.channel_label.set_text(ch_line)
            self.build_label.set_text(build_line)
        return False

    def _monitor_geometry(self):
        monitor = _monitor_for_pointer(self.Gdk)
        if monitor is None:
            return None, None
        geom = monitor.get_geometry()
        return monitor, (geom.x, geom.y, geom.width, geom.height)

    def _configure_anchor_placement(self):
        if self._placed:
            return
        if self.anchor == "center":
            self._placed = True
            return
        monitor, geom_tuple = self._monitor_geometry()
        placement = compute_anchor_placement(
            self.anchor, UPDATER_WIDTH, 320, BAR_HEIGHT, geom_tuple
        )
        LayerShell = _import_layer_shell()
        if LayerShell is not None and LayerShell.is_supported():
            LayerShell.init_for_window(self.win)
            LayerShell.set_namespace(self.win, UPDATER_NAMESPACE)
            LayerShell.set_layer(self.win, LayerShell.Layer.OVERLAY)
            LayerShell.set_exclusive_zone(self.win, placement["exclusive_zone"])
            # ON_DEMAND allows the separate --askpass password dialog to take focus cleanly.
            LayerShell.set_keyboard_mode(self.win, LayerShell.KeyboardMode.ON_DEMAND)
            edge_map = {
                "top": LayerShell.Edge.TOP,
                "bottom": LayerShell.Edge.BOTTOM,
                "left": LayerShell.Edge.LEFT,
                "right": LayerShell.Edge.RIGHT,
            }
            wanted = set(placement["edges"])
            for name, edge in edge_map.items():
                LayerShell.set_anchor(self.win, edge, name in wanted)
                LayerShell.set_margin(self.win, edge, placement["margins"].get(name, 0))
            if monitor is not None:
                LayerShell.set_monitor(self.win, monitor)
            self._using_layer_shell = True
            self._placed = True
            return
        self.win.set_type_hint(self.Gdk.WindowTypeHint.DIALOG)
        self._placed = True

    def _sync_window_geometry(self):
        _monitor, geom_tuple = self._monitor_geometry()
        probe = compute_anchor_placement(
            self.anchor, UPDATER_WIDTH, 320, BAR_HEIGHT, geom_tuple
        )
        target_w = probe["clamped_width"]
        max_h = probe["max_height"]
        log_h = probe["log_height"]
        self.frame.set_size_request(target_w, -1)
        self.log_scroll.set_propagate_natural_height(False)
        self.log_scroll.set_min_content_height(log_h)
        self.log_scroll.set_max_content_height(log_h)
        self.log_scroll.set_size_request(-1, log_h)
        _min_h, nat_h = self.frame.get_preferred_height_for_width(target_w)
        target_h = min(max_h, max(1, nat_h))
        self.win.resize(target_w, target_h)
        if self.anchor != "center" and not self._using_layer_shell:
            placed = compute_anchor_placement(
                self.anchor, target_w, target_h, BAR_HEIGHT, geom_tuple
            )
            self.win.move(placed["fallback_x"], placed["fallback_y"])
        return target_w, target_h

    def set_log_expanded(self, expanded):
        self.log_expanded = bool(expanded)
        self.log_scroll.set_visible(self.log_expanded)
        self.log_scroll.set_no_show_all(not self.log_expanded)
        self.log_toggle_btn.set_label(
            "▾ Hide output log" if self.log_expanded else "▸ Show output log"
        )
        self._sync_window_geometry()

    def append_log(self, raw_text):
        cleaned = strip_ansi(raw_text)
        if not cleaned:
            return
        self.full_log_chunks.append(cleaned)
        end_iter = self.log_buffer.get_end_iter()
        self.log_buffer.insert(end_iter, cleaned)
        mark = self.log_buffer.create_mark(None, self.log_buffer.get_end_iter(), False)
        self.log_view.scroll_to_mark(mark, 0.0, False, 0.0, 1.0)

        for line in cleaned.splitlines():
            new_stage = detect_stage(line, self.current_stage)
            if new_stage != self.current_stage:
                self.current_stage = new_stage
                self.stage_label.set_text(self.current_stage)

    def _set_pill(self, text, cls=None):
        ctx = self.status_pill.get_style_context()
        ctx.remove_class("error")
        ctx.remove_class("success")
        if cls:
            ctx.add_class(cls)
        self.status_pill.set_text(text)

    def _start_pulse(self):
        self._stop_pulse()

        def _tick():
            if self.state != "running":
                self.pulse_source = None
                return False
            self.progress_bar.pulse()
            return True

        self.pulse_source = self.GLib.timeout_add(120, _tick)

    def _stop_pulse(self):
        if self.pulse_source is not None:
            self.GLib.source_remove(self.pulse_source)
            self.pulse_source = None

    def _apply_completion_button_visibility(self):
        """Show Close always; show Log out / Reboot only when actually required."""
        self.close_btn.set_no_show_all(False)
        self.close_btn.set_visible(True)
        self.logout_btn.set_no_show_all(not self.needs_logout)
        self.logout_btn.set_visible(self.needs_logout)
        self.reboot_btn.set_no_show_all(not self.needs_reboot)
        self.reboot_btn.set_visible(self.needs_reboot)

    def _enter_running_view(self):
        self.state = "running"
        self.needs_logout = False
        self.needs_reboot = False
        self.set_hold_open(True)
        self.subtitle_label.set_text("Applying updates — window will stay open when finished")
        self._set_pill("Updating…")
        self.close_x_btn.set_sensitive(False)
        self.stack.set_visible_child_name("active")
        self.progress_box.set_visible(True)
        self.progress_box.set_no_show_all(False)
        self.banner_box.set_visible(False)
        self.banner_box.set_no_show_all(True)
        self.completion_actions.set_visible(False)
        self.completion_actions.set_no_show_all(True)
        self._apply_completion_button_visibility()
        self.action_feedback.set_visible(False)
        self.action_feedback.set_no_show_all(True)
        self.set_log_expanded(False)
        self._start_pulse()

    def enter_completion_view(self, exit_code):
        """Transition to success, up-to-date, or error state. Never auto-closes."""
        self._stop_pulse()
        self.close_x_btn.set_sensitive(True)
        self.progress_box.set_visible(False)
        self.progress_box.set_no_show_all(True)

        ctx = self.banner_box.get_style_context()
        for c in ("success", "up-to-date", "error"):
            ctx.remove_class(c)

        log_text = "".join(self.full_log_chunks)
        advice = parse_post_update_advice(log_text)
        self.needs_logout = bool(advice["needs_logout"])
        self.needs_reboot = bool(advice["needs_reboot"])

        if exit_code != 0:
            self.state = "error"
            ctx.add_class("error")
            self._set_pill("Failed", "error")
            self.subtitle_label.set_text("Update stopped with an error — review details below")
            self.banner_title.set_text(f"Update failed (exit code {exit_code})")
            self.banner_body.set_text(
                "The updater did not complete cleanly. Check the output log below before closing."
            )
            self.set_log_expanded(True)
        elif detect_up_to_date(log_text, exit_code):
            self.state = "up-to-date"
            ctx.add_class("up-to-date")
            self._set_pill("Up to date", "success")
            self.subtitle_label.set_text("Nothing needed updating")
            self.banner_title.set_text("Already up to date")
            self.banner_body.set_text(
                "demiArch and your packages are already up to date. Close when ready."
            )
        else:
            self.state = "complete"
            ctx.add_class("success")
            self._set_pill("Complete", "success")
            self.subtitle_label.set_text("Update finished — choose what to do next")
            self.banner_title.set_text("Update complete")
            if self.needs_reboot and self.needs_logout:
                body = (
                    "demiArch and system packages have been updated. "
                    "A reboot or log out is required to finish applying the update."
                )
            elif self.needs_reboot:
                body = (
                    "demiArch and system packages have been updated. "
                    "A reboot is required so the system does not keep running mismatched versions."
                )
            elif self.needs_logout:
                body = (
                    "demiArch and system packages have been updated. "
                    "Log out and back in so the running session picks up the updated desktop."
                )
            else:
                body = (
                    "demiArch and system packages have been updated. "
                    "No restart or log out is needed."
                )
            self.banner_body.set_text(body)

        self.banner_box.set_no_show_all(False)
        self.banner_box.set_visible(True)
        self.banner_box.show_all()
        self._apply_completion_button_visibility()
        self.completion_actions.set_no_show_all(False)
        self.completion_actions.set_visible(True)
        self.completion_actions.show_all()
        self.set_hold_open(False)
        self._sync_window_geometry()

    def start_update(self):
        if self.state != "initial":
            return
        self._enter_running_view()
        self.append_log(f"$ {' '.join(self.update_cmd)}\n")

        env = dict(os.environ)
        env["NO_COLOR"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        if not env.get("SUDO_ASKPASS"):
            self.askpass_wrapper = create_askpass_wrapper(__file__, env)
            env["SUDO_ASKPASS"] = self.askpass_wrapper

        def _runner():
            rc = 1
            try:
                self.proc = subprocess.Popen(
                    self.update_cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                assert self.proc.stdout is not None
                for line in self.proc.stdout:
                    self.GLib.idle_add(self.append_log, line)
                rc = self.proc.wait()
            except OSError as exc:
                self.GLib.idle_add(self.append_log, f"Failed to start updater: {exc}\n")
                rc = 127
            finally:
                self.proc = None
                cleanup_askpass_wrapper(self.askpass_wrapper)
                self.askpass_wrapper = None
                self._refresh_bar_cache_background()
                self.GLib.idle_add(self.enter_completion_view, rc)

        threading.Thread(target=_runner, daemon=True).start()

    def _refresh_bar_cache_background(self):
        if not self.refresh_cmd:
            return
        try:
            subprocess.Popen(
                self.refresh_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            pass

    def trigger_logout(self):
        self._run_session_action(
            self.logout_cmd,
            "Could not log out: hyprctl did not answer. Log out with Super+Escape.",
        )

    def trigger_reboot(self):
        self._run_session_action(
            self.reboot_cmd,
            "Could not reboot: systemctl reboot failed. Restart with Super+Escape.",
        )

    def _run_session_action(self, cmd, error_msg):
        try:
            res = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if res.returncode != 0:
                self._show_action_feedback(error_msg)
        except OSError:
            self._show_action_feedback(error_msg)

    def _show_action_feedback(self, msg):
        self.action_feedback.set_text(msg)
        self.action_feedback.set_no_show_all(False)
        self.action_feedback.set_visible(True)

    def _apply_preview_state(self, mode):
        self._populate_initial_status(self.status_data)
        if mode == "initial":
            self.stack.set_visible_child_name("initial")
            return
        self._enter_running_view()
        if mode == "running":
            self.current_stage = "Updating system packages…"
            self.stage_label.set_text(self.current_stage)
            self.progress_bar.set_fraction(0.45)
            self._stop_pulse()
            self.append_log(
                "Channel: staging\n"
                "Drift: #155 > #159\n"
                "Snapshot: snapper snapshot 42 taken\n"
                "Synchronizing package databases...\n"
                "Upgrading linux (6.12.1 -> 6.12.2)...\n"
            )
            return
        if mode == "error":
            self.append_log(
                "Channel: staging\n"
                "Drift: #155 > #159\n"
                "Synchronizing package databases...\n"
                "error: failed retrieving file 'core.db' from mirror.example.org\n"
                "error: failed to synchronize all databases (unable to lock database)\n"
            )
            self.enter_completion_view(1)
            return
        if mode == "complete":
            self.append_log(
                "Channel: stable\n"
                "Version: 0.1.23 > 0.1.24\n"
                "New toolbox installed.\n"
                "Upgrading 14 system packages...\n"
                "Refreshing desktop & bar...\n"
                "Done.\n"
            )
            self.enter_completion_view(0)
            return

    def _bind_single_instance_socket(self):
        rdir = runtime_dir()
        try:
            os.makedirs(rdir, exist_ok=True)
        except OSError:
            return
        self.sock_path = os.path.join(rdir, "demiarch-updater.sock")
        try:
            if os.path.exists(self.sock_path):
                os.unlink(self.sock_path)
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(self.sock_path)
            s.listen(4)
            s.setblocking(False)
            self.sock = s
            self.sock_watch = self.GLib.io_add_watch(
                s.fileno(), self.GLib.IO_IN, self._on_socket_accept
            )
        except OSError:
            self.sock = None

    def _on_socket_accept(self, _fd, _cond):
        if not self.sock:
            return False
        try:
            conn, _ = self.sock.accept()
            with conn:
                conn.settimeout(0.2)
                try:
                    data = conn.recv(64)
                except OSError:
                    data = b""
                if data.startswith(b"present"):
                    self.win.present()
                conn.sendall(b"ok\n")
        except OSError:
            pass
        return True

    def _cleanup_socket(self):
        if self.sock_watch is not None:
            self.GLib.source_remove(self.sock_watch)
            self.sock_watch = None
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self.sock_path and os.path.exists(self.sock_path):
            try:
                os.unlink(self.sock_path)
            except OSError:
                pass

    def _on_header_drag(self, _widget, event):
        if self._using_layer_shell:
            return False
        if event.button == 1:
            self.win.begin_move_drag(
                event.button, int(event.x_root), int(event.y_root), event.time
            )
            return True
        return False

    def _create_backdrop(self):
        return _UpdaterBackdrop(self._on_outside_click, self.Gdk, self.Gtk)

    def _destroy_backdrop(self):
        if self._backdrop is not None:
            self._backdrop.destroy()
            self._backdrop = None

    def _cancel_focus_out_timer(self):
        if self._focus_out_source is not None:
            self.GLib.source_remove(self._focus_out_source)
            self._focus_out_source = None

    def set_hold_open(self, hold):
        """Hold the panel open while an update or askpass dialog is active."""
        self.hold_open = bool(hold)
        if self.hold_open:
            self._cancel_focus_out_timer()
        if self._backdrop is not None:
            if self.hold_open:
                self._backdrop.hide()
            else:
                self._backdrop.show()

    def _on_outside_click(self):
        if self.hold_open or self.state == "running":
            return
        self.request_close()

    def _on_focus_out(self, *_args):
        if self.anchor == "center" or self.hold_open or self.state == "running":
            return False
        self._cancel_focus_out_timer()
        self._focus_out_source = self.GLib.timeout_add(
            120, self._close_if_still_unfocused
        )
        return False

    def _close_if_still_unfocused(self):
        self._focus_out_source = None
        if self.anchor == "center" or self.hold_open or self.state == "running":
            return False
        if not self.win.has_toplevel_focus():
            self.request_close()
        return False

    def _on_win_destroy(self, *_args):
        self._cancel_focus_out_timer()
        self._destroy_backdrop()
        _hide_bar_button_overlay(self)

    def _on_key_press(self, _win, event):
        if event.keyval == self.Gdk.KEY_Escape and self.state in ("initial", "complete", "up-to-date", "error"):
            self.request_close()
            return True
        return False

    def _on_delete(self, *_args):
        if self.state == "running":
            return True  # prevent accidental close mid-update
        self.request_close()
        return False

    def request_close(self):
        if self.state == "running":
            return
        self._closed = True
        self._cancel_focus_out_timer()
        self._destroy_backdrop()
        _hide_bar_button_overlay(self)
        self._stop_pulse()
        cleanup_askpass_wrapper(self.askpass_wrapper)
        self.askpass_wrapper = None
        self._cleanup_socket()
        if self.Gtk.main_level() > 0:
            self.Gtk.main_quit()

    def show(self):
        self._configure_anchor_placement()
        self.win.show_all()
        if self.state == "initial":
            self.stack.set_visible_child_name("initial")
        elif self.state == "running":
            self.stack.set_visible_child_name("active")
            self.progress_box.set_visible(True)
            self.banner_box.set_visible(False)
            self.completion_actions.set_visible(False)
            self._apply_completion_button_visibility()
            self.action_feedback.set_visible(False)
            self.log_scroll.set_visible(self.log_expanded)
        else:
            self.stack.set_visible_child_name("active")
            self.progress_box.set_visible(False)
            self.banner_box.set_visible(True)
            self._apply_completion_button_visibility()
            self.completion_actions.set_visible(True)
            self.action_feedback.set_visible(False)
            self.log_scroll.set_visible(self.log_expanded)
        if self.anchor != "center" and self._using_layer_shell:
            if self._backdrop is None:
                self._backdrop = self._create_backdrop()
            if not self.hold_open and self.state != "running":
                self._backdrop.show()
            else:
                self._backdrop.hide()
        if self.anchor != "center" and self._using_layer_shell:
            # Keep the clicked updates button visible above the corner panel (#354).
            dg = _import_demiarch_gtk()
            if dg is not None:
                dg.show_bar_button_overlay(self, self.anchor, self.request_close)
        self._sync_window_geometry()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Native GTK3 demiArch Updater")
    parser.add_argument("--askpass", nargs="?", const="", default=None,
                        help="Run as a GTK3 SUDO_ASKPASS dialog")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print parsed identity and pending updates without opening GTK")
    parser.add_argument("--json", action="store_true",
                        help="With --dry-run, emit JSON")
    parser.add_argument("--anchor", "--corner", dest="anchor", default=None,
                        help="Anchor corner/edge (center, southeast, northeast, southwest, northwest, north, south, east, west)")
    parser.add_argument("--preview-state", choices=("initial", "running", "error", "complete"),
                        default=None, help="Render a specific state for visual verification")
    args = parser.parse_args(argv)

    if args.askpass is not None:
        return run_askpass_dialog(args.askpass or None)

    if args.dry_run:
        status = collect_initial_status()
        if args.json:
            print(json.dumps({
                "channel": status["channel"],
                "channel_line": status["channel_line"],
                "build_line": status["build_line"],
                "rows": status["rows"],
            }))
        else:
            print(status["channel_line"])
            print(status["build_line"])
            for r in status["rows"]:
                print(f"{r['label']}: {r['value']} ({r['detail']})")
        return 0

    if not args.preview_state:
        sock_path = os.path.join(runtime_dir(), "demiarch-updater.sock")
        if _try_focus_existing(sock_path):
            return 0

    app = UpdaterWindow(preview_state=args.preview_state, anchor=args.anchor)
    app.show()
    app.Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
