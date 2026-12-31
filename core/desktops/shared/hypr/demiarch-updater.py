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
import time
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
  background-color: alpha({surface}, 0.88);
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
.demiarch-updater-transition {{
  color: {primary};
  font-size: 9.5pt;
  font-weight: bold;
}}
.demiarch-updater-banner.error .demiarch-updater-transition {{
  color: {text};
}}
.demiarch-updater-auth-card {{
  background-color: {container};
  border: 1px solid alpha({primary}, 0.55);
  border-radius: 8px;
  padding: 12px 14px;
}}
.demiarch-updater-auth-error {{
  color: {urgent};
  font-size: 9pt;
  font-weight: bold;
}}
.demiarch-updater-notice {{
  border-radius: 8px;
  padding: 10px 12px;
  border-width: 1px;
  border-style: solid;
}}
.demiarch-updater-notice.warning {{
  background-color: alpha({warning}, 0.14);
  border-color: alpha({warning}, 0.58);
}}
.demiarch-updater-notice.danger {{
  background-color: alpha({urgent}, 0.14);
  border-color: alpha({urgent}, 0.62);
}}
.demiarch-updater-notice.info {{
  background-color: alpha({primary}, 0.10);
  border-color: alpha({primary}, 0.40);
}}
.demiarch-updater-notice-title {{
  font-weight: bold;
  font-size: 10pt;
  color: {text};
}}
.demiarch-updater-notice.warning .demiarch-updater-notice-title {{
  color: {warning};
}}
.demiarch-updater-notice.danger .demiarch-updater-notice-title {{
  color: {urgent};
}}
.demiarch-updater-notice.info .demiarch-updater-notice-title {{
  color: {primary};
}}
.demiarch-updater-notice-item {{
  color: {text};
  font-size: 9.2pt;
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
.demiarch-updater-frame combobox.demiarch-updater-channel button {{
  background-color: {container};
  background-image: none;
  color: {text};
  border: 1px solid alpha({primary}, 0.35);
  border-radius: 7px;
  padding: 4px 10px;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-updater-frame combobox.demiarch-updater-channel button:hover {{
  background-color: alpha({primary}, 0.18);
  border-color: {primary};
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
        Channel: main
        Version: X > Y            (no 'v' prefix; or 'Version: X (up to date)' when equal)
    - Staging / branch:
        Channel: staging
        Drift: #installed > #available
    """
    ch = (channel or "main").strip() or "main"
    label = "main" if ch in ("main", "stable") else ch
    note = ""
    if chosen_ref and not (chosen_ref == ch and ch not in ("main", "stable")):
        note = f" (--ref {chosen_ref} is used for this run)"
    channel_line = f"Channel: {label}{note}"

    is_release_target = (
        label == "main"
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


def _version_at_least(installed, target):
    """True when both are plain dotted numeric versions and installed >= target."""
    a = strip_version_prefix(installed)
    b = strip_version_prefix(target)
    if not a or not b:
        return False
    if not (re.match(r"^[0-9]+(?:\.[0-9]+)*$", a) and re.match(r"^[0-9]+(?:\.[0-9]+)*$", b)):
        return False
    pa = [int(x) for x in a.split(".")]
    pb = [int(x) for x in b.split(".")]
    n = max(len(pa), len(pb))
    pa.extend([0] * (n - len(pa)))
    pb.extend([0] * (n - len(pb)))
    return pa >= pb


def read_installed_version(state=None, toolbox_dir=None):
    # Installed toolbox VERSION matches "demiarch version" and updates.sh; state.conf can lag.
    tb = toolbox_dir or os.environ.get("DEMIARCH_TOOLBOX_DIR") or "/usr/local/lib/demiarch"
    try:
        with open(os.path.join(tb, "VERSION"), encoding="utf-8", errors="replace") as fh:
            ver = strip_version_prefix(fh.readline().strip())
            if ver:
                return ver
    except OSError:
        pass
    st = state if state is not None else parse_state_conf()
    if st.get("DEMIARCH_VERSION"):
        return strip_version_prefix(st["DEMIARCH_VERSION"])
    return ""


def summarize_pending_updates(cache, state=None, channel=None, installed_version=None):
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
    inst_ver = installed_version
    if inst_ver is None and state is not None:
        inst_ver = read_installed_version(st)
    if rel_state == "behind" and inst_ver and rel_tag and _version_at_least(inst_ver, rel_tag):
        rel_state = "current"
        rel = 0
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


GPU_DRIVER_STAGE = "Installing GPU drivers…"

# The snapper step prints "==> Snapshot" and "✓ snapshot N taken; ...". Neither says
# "snapper" or "taking", so the label used to miss the snapshot phase (#566).
_SNAPSHOT_TAKEN_RE = re.compile(r"^(?:✓\s*)?snapshot \d+ taken\b")


def _is_snapshot_line(low):
    if low.lstrip("=> ✓").strip() == "snapshot":
        return True
    if _SNAPSHOT_TAKEN_RE.match(low):
        return True
    return "snapshot" in low and ("snapper" in low or "taking" in low or "snapshot" == low)


# pacman prints "upgrading mesa..." into the GUI updater's pipe, and
# "( 3/40) upgrading mesa [#...] 100%" on a terminal.
_PACKAGE_OP_RE = re.compile(
    r"^\((?:\s*\d+\s*/\s*\d+\s*)\)\s+(installing|upgrading|downgrading|reinstalling|removing)\s+(\S+)"
    r"|^(installing|upgrading|downgrading|reinstalling|removing)\s+([a-z0-9@._+-]+)\.\.\.$"
)
_GPU_DRIVER_RE = re.compile(
    r"(?:lib32-)?(?:"
    r"nvidia(?:-\d+xx)?(?:-open)?(?:-dkms|-lts|-zen|-hardened|-rt)?|nvidia(?:-\d+xx)?-utils"
    r"|mesa|vulkan-(?:radeon|intel|nouveau|swrast|virtio|asahi|freedreno|panfrost|broadcom|dzn)"
    r"|intel-media-driver|libva-nvidia-driver"
    r")"
)
_HOOK_RE = re.compile(r"^\(\s*\d+\s*/\s*\d+\s*\)\s+.+$")

# Arch's DKMS hook prints "==> dkms install --no-depmod nvidia/VERSION -k KERNEL".
# DKMS itself prints "Autoinstall of module nvidia/VERSION for kernel KERNEL (ARCH)".
_DKMS_BUILD_RE = re.compile(
    r"^(?:==>\s*)?dkms\s+(?:install|build)\s+(?:--no-depmod\s+)?(?:-m\s+)?(\S+)"
    r"|^autoinstall of module\s+(\S+?)/\S+\s+for kernel\s+"
)
_NVIDIA_MODULE_RE = re.compile(r"nvidia(?:[-_]\w*)?")


def detect_stage(line, current_stage="Preparing update…"):
    """Infer a concise progress stage label from a line of demiarch update output."""
    low = strip_ansi(line).strip().lower()
    if not low:
        return current_stage
    if "sudo" in low and ("password" in low or "auth" in low):
        return "Authenticating…"
    if low.startswith("channel:") or low.startswith("drift:") or low.startswith("version:"):
        return "Checking channel & version…"

    if low == "==> system upgrade":
        return "Updating system packages…"
    if low == "==> rebuild":
        return "Refreshing desktop & bar…"
    if low.lstrip("=> ").strip() == "restart or log out":
        return "Finishing up…"

    package = _PACKAGE_OP_RE.match(low)
    if package:
        action = package.group(1) or package.group(3)
        name = package.group(2) or package.group(4)
        if action != "removing" and _GPU_DRIVER_RE.fullmatch(name):
            return GPU_DRIVER_STAGE
        if current_stage == GPU_DRIVER_STAGE:
            return "Updating system packages…"

    dkms = _DKMS_BUILD_RE.match(low)
    if dkms:
        module = (dkms.group(1) or dkms.group(2)).split("/", 1)[0]
        if _NVIDIA_MODULE_RE.fullmatch(module):
            return GPU_DRIVER_STAGE
        if current_stage == GPU_DRIVER_STAGE:
            return "Updating system packages…"

    if current_stage == GPU_DRIVER_STAGE:
        if (
            low == ":: running post-transaction hooks..."
            or _HOOK_RE.match(low)
            or low.startswith("==> depmod ")
            or low.startswith("autoinstall on ")
        ):
            return "Updating system packages…"
        # Internal DKMS messages can contain "done", "complete" or other words.
        # Keep the GPU label until the next package, module, hook or update step.
        if not low.startswith("==>") or low.startswith((
            "==> warning:", "==> building module", "==> cleaning build area",
        )):
            if not _is_snapshot_line(low):
                return GPU_DRIVER_STAGE

    if _is_snapshot_line(low):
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


# A banner narrowed to a small terminal has a short border (#389).
_BANNER_BORDER_RE = re.compile(r"^#{4,}$")
_BANNER_BOILERPLATE_PREFIXES = (
    "a reboot is needed",
    "mismatched versions:",
    "restart when you are ready",
    "log out when you are ready",
)
_CHANNEL_LOG_RE = re.compile(r"^Channel:\s*([^\s(]+)", re.IGNORECASE)
_VERSION_LOG_RE = re.compile(
    r"^Version:\s*v?([0-9][^\s>]*)\s*(?:>|->)\s*v?([^\s]+)", re.IGNORECASE
)
_DRIFT_LOG_RE = re.compile(
    r"^Drift:\s*#?([^\s>]+)\s*(?:>|->)\s*#?([^\s]+)", re.IGNORECASE
)
_TOOLBOX_UPDATED_RE = re.compile(
    r"demiArch updated:\s*v?([^\s]+)\s*->\s*v?([^\s(]+)(?:\s*\(([0-9a-f]{7,40})\b)?",
    re.IGNORECASE,
)
_NOW_RUNNING_RE = re.compile(r"now running demiArch\s+v?([^\s]+)", re.IGNORECASE)


def parse_post_update_advice(log_text):
    """Parse exact reboot/logout advice banners emitted by core/tools/update.

    core/tools/update's after_update_prompt() prints boxed banners containing
    'RESTART REQUIRED' when a reboot is needed and 'LOG OUT AND BACK IN REQUIRED'
    when logging out and back in is needed, or 'no restart or log out needed'
    when neither applies.
    """
    notices = parse_post_update_notices(log_text)
    return {
        "needs_reboot": notices["needs_reboot"],
        "needs_logout": notices["needs_logout"],
    }



def _is_banner_boilerplate(text):
    low = text.strip().lower()
    if not low:
        return True
    return any(low.startswith(p) for p in _BANNER_BOILERPLATE_PREFIXES)


def parse_post_update_notices(log_text, captured_notifications=None):
    """Extract structured reboot/relog reasons and captured notifications for in-window display."""
    needs_reboot = False
    needs_logout = False
    reboot_reasons = []
    relog_reasons = []
    extra_notices = []

    active_kind = None
    # Reasons of the banner being read, as [text, indent of its "- ", open for continuation].
    # A banner narrowed to the terminal (#389) wraps long reasons onto continuation lines,
    # which are indented further than their "- " item.
    banner_items = []

    def finish_banner():
        nonlocal active_kind
        if active_kind is not None:
            target = reboot_reasons if active_kind == "reboot" else relog_reasons
            for item, _indent, _open in banner_items:
                if item not in target:
                    target.append(item)
        banner_items.clear()
        active_kind = None

    for raw_line in strip_ansi(log_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _BANNER_BORDER_RE.match(line):
            finish_banner()
            continue
        if REBOOT_BANNER_RE.match(line):
            finish_banner()
            needs_reboot = True
            active_kind = "reboot"
            continue
        if LOGOUT_BANNER_RE.match(line):
            finish_banner()
            needs_logout = True
            active_kind = "relog"
            continue
        if active_kind is None:
            continue
        body = raw_line.rstrip()
        if body.lstrip().startswith("#"):
            body = body.lstrip()[1:]
            if body.endswith("#"):
                body = body[:-1]
            # Drop the box padding but keep the indentation of the text itself.
            if body.startswith("  "):
                body = body[2:]
            elif body.startswith(" "):
                body = body[1:]
        body = body.rstrip()
        inner = body.strip()
        indent = len(body) - len(body.lstrip(" "))
        if _is_banner_boilerplate(inner):
            for entry in banner_items:
                entry[2] = False
            continue
        if inner.startswith("- "):
            item = inner[2:].strip()
            if item and not _is_banner_boilerplate(item):
                banner_items.append([item, indent, True])
            continue
        if banner_items and banner_items[-1][2] and indent > banner_items[-1][1]:
            banner_items[-1][0] = f"{banner_items[-1][0]} {inner}".strip()
            continue
        # Lines that are neither items nor their continuations are not reasons.
    finish_banner()

    seen_extra = set()
    for note in captured_notifications or ():
        if not isinstance(note, dict):
            continue
        summary = str(note.get("summary") or "").strip()
        body = str(note.get("body") or "").strip()
        urgency = str(note.get("urgency") or "normal").strip().lower()
        if not summary and not body:
            continue
        low_sum = summary.lower()
        if low_sum == "restart required":
            needs_reboot = True
            for bl in body.splitlines():
                bl = bl.strip()
                if bl.startswith("- "):
                    bl = bl[2:].strip()
                if bl and not _is_banner_boilerplate(bl) and bl not in reboot_reasons:
                    reboot_reasons.append(bl)
            continue
        if low_sum == "log out and back in required":
            needs_logout = True
            for bl in body.splitlines():
                bl = bl.strip()
                if bl.startswith("- "):
                    bl = bl[2:].strip()
                if bl and not _is_banner_boilerplate(bl) and bl not in relog_reasons:
                    relog_reasons.append(bl)
            continue
        key = (summary, body)
        if key not in seen_extra:
            seen_extra.add(key)
            extra_notices.append({"urgency": urgency, "summary": summary, "body": body})

    return {
        "needs_reboot": needs_reboot,
        "needs_logout": needs_logout,
        "reboot_reasons": reboot_reasons,
        "relog_reasons": relog_reasons,
        "extra_notices": extra_notices,
    }


def _short_commit(commit):
    c = str(commit or "").strip()
    if len(c) >= 7 and re.fullmatch(r"[0-9a-fA-F]{7,40}", c):
        return c[:7].lower()
    return ""


def parse_applied_transition(
    log_text,
    pre_status=None,
    post_status=None,
    up_to_date=False,
    exit_code=0,
):
    """Determine the applied version or drift transition from log output + pre/post state."""
    pre = pre_status or {}
    post = post_status or {}
    channel = (pre.get("channel") or "main").strip() or "main"

    ver_from = strip_version_prefix(pre.get("installed_version"))
    ver_to = strip_version_prefix(post.get("installed_version"))
    drift_from = str(pre.get("installed_drift") or "").lstrip("#").strip()
    drift_to = str(post.get("installed_drift") or "").lstrip("#").strip()
    commit_from = _short_commit(pre.get("installed_commit"))
    commit_to = _short_commit(post.get("installed_commit"))

    log_ver_from = ""
    log_ver_to = ""
    log_drift_from = ""
    log_drift_to = ""
    log_commit_to = ""
    saw_version_line = False
    saw_drift_line = False

    for raw_line in strip_ansi(log_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_ch = _CHANNEL_LOG_RE.match(line)
        if m_ch:
            channel = m_ch.group(1).strip()
            continue
        m_ver = _VERSION_LOG_RE.match(line)
        if m_ver:
            saw_version_line = True
            if m_ver.group(1) != "?":
                log_ver_from = strip_version_prefix(m_ver.group(1))
            if m_ver.group(2) != "?":
                log_ver_to = strip_version_prefix(m_ver.group(2))
            continue
        m_dr = _DRIFT_LOG_RE.match(line)
        if m_dr:
            saw_drift_line = True
            if m_dr.group(1) != "?":
                log_drift_from = m_dr.group(1).lstrip("#")
            if m_dr.group(2) != "?":
                log_drift_to = m_dr.group(2).lstrip("#")
            continue
        m_upd = _TOOLBOX_UPDATED_RE.search(line)
        if m_upd:
            if m_upd.group(1) and m_upd.group(1) != "unknown":
                log_ver_from = strip_version_prefix(m_upd.group(1))
            if m_upd.group(2):
                log_ver_to = strip_version_prefix(m_upd.group(2))
            if m_upd.group(3):
                log_commit_to = _short_commit(m_upd.group(3))
            continue
        m_now = _NOW_RUNNING_RE.search(line)
        if m_now:
            log_ver_to = strip_version_prefix(m_now.group(1))

    is_drift = saw_drift_line or (channel not in ("main", "stable") and not saw_version_line)

    if is_drift:
        d_from = log_drift_from or drift_from
        d_to = log_drift_to or drift_to
        if not d_from and not d_to:
            d_from = commit_from
            d_to = log_commit_to or commit_to
        elif d_from and not d_to:
            d_to = d_from
        elif d_to and not d_from:
            d_from = d_to

        if d_from and d_to:
            if d_from != d_to:
                if exit_code == 0:
                    label = f"Drift: #{d_from} -> #{d_to}"
                else:
                    label = f"Target drift: #{d_from} -> #{d_to} (not completed)"
                return {
                    "kind": "drift",
                    "from": d_from,
                    "to": d_to,
                    "changed": exit_code == 0,
                    "label": label,
                }
            if up_to_date:
                suffix = " (up to date)"
            elif exit_code == 0:
                suffix = " (system packages updated)"
            else:
                suffix = ""
            return {
                "kind": "drift",
                "from": d_from,
                "to": d_to,
                "changed": False,
                "label": f"Drift: #{d_to}{suffix}",
            }

    v_from = log_ver_from or ver_from
    v_to = log_ver_to or ver_to or v_from
    if v_from and v_to:
        if v_from != v_to:
            if exit_code == 0:
                label = f"Version: {v_from} -> {v_to}"
            else:
                label = f"Target version: {v_from} -> {v_to} (not completed)"
            return {
                "kind": "version",
                "from": v_from,
                "to": v_to,
                "changed": exit_code == 0,
                "label": label,
            }
        if up_to_date:
            suffix = " (up to date)"
        elif exit_code == 0:
            suffix = " (system packages updated)"
        else:
            suffix = ""
        return {
            "kind": "version",
            "from": v_from,
            "to": v_to,
            "changed": False,
            "label": f"Version: {v_to}{suffix}",
        }

    return {"kind": "version", "from": "", "to": "", "changed": False, "label": ""}


def find_demiarch_cmd():
    if os.environ.get("DEMIARCH_COMMAND"):
        return os.environ["DEMIARCH_COMMAND"]
    here = os.path.dirname(os.path.realpath(__file__))
    toolbox_bin = os.path.normpath(os.path.join(here, "..", "..", "..", "bin", "demiarch"))
    if os.access(toolbox_bin, os.X_OK):
        return toolbox_bin
    found = shutil.which("demiarch")
    return found or "/usr/local/bin/demiarch"



def auto_update_state_path():
    """The state file that holds DEMIARCH_AUTO_UPDATE (#390)."""
    if os.environ.get("DEMIARCH_STATE_FILE"):
        return os.environ["DEMIARCH_STATE_FILE"]
    return os.environ.get("DEMIARCH_DESTDIR", "") + "/etc/demiarch/state.conf"


def read_auto_update_status():
    """Automatic updates (#390): on only when DEMIARCH_AUTO_UPDATE is "on" in the state
    file, the same rule as "demiarch auto-update status". Missing or anything else is off,
    the default. Read directly so opening the window never waits on another command.
    """
    value = ""
    try:
        with open(auto_update_state_path(), encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if line.startswith("DEMIARCH_AUTO_UPDATE="):
                    value = line.split("=", 1)[1].strip()
                    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
                        value = value[1:-1]
                    break
    except OSError:
        pass
    return {"auto_update": "on" if value == "on" else "off", "default": "off"}


def auto_update_custom_schedule():
    """A readable custom schedule, or None for the original daily schedule."""
    value = parse_state_conf(auto_update_state_path()).get("DEMIARCH_AUTO_UPDATE_SCHEDULE") or ""
    parts = value.split(" ")
    days = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
            "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}
    if len(parts) == 2 and parts[0] == "daily" and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", parts[1]):
        return "every day at " + parts[1]
    if len(parts) == 3 and parts[0] == "weekly" and parts[1] in days and re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", parts[2]):
        return "every " + days[parts[1]] + " at " + parts[2]
    return None


KNOWN_CHANNELS = ("main", "staging")


def read_saved_channel(path=None):
    """The saved update channel (#401): DEMIARCH_CHANNEL in the state file, "main" when
    none is saved. "stable" means main, the same as "demiarch channel"."""
    value = (parse_state_conf(path or auto_update_state_path()).get("DEMIARCH_CHANNEL") or "").strip()
    if not value or value == "stable":
        return "main"
    return value


def channel_choice_label(name):
    if name == "main":
        return "Stable (main)"
    if name == "staging":
        return "Staging"
    return name


def channel_choices(current):
    """Channels offered by the Update channel dropdown: main, staging, and the saved
    channel when it is some other branch."""
    names = list(KNOWN_CHANNELS)
    if current and current not in names:
        names.append(current)
    return names


def channel_detail_text(name):
    if name == "main":
        return "Follows the latest stable demiArch release. Changes apply on the next update."
    if name == "staging":
        return "Follows the staging branch with upcoming fixes and features. Changes apply on the next update."
    return f"Follows the {name} branch. Changes apply on the next update."


def adjacent_control_edges(cards):
    """cards: lists of control kinds per card, top to bottom. True when one card ends with
    a control and the next card starts with the same kind of control (the adjacent-control
    rule), for example two switches or two dropdowns touching across the gap."""
    for above, below in zip(cards, cards[1:]):
        if above and below and above[-1] == below[0]:
            return True
    return False


def auto_update_card_edges(cards):
    """cards: lists of widget kinds per card, top to bottom. True when one card ends with a
    switch and the next card starts with a switch (the adjacent-toggle rule)."""
    for above, below in zip(cards, cards[1:]):
        if above and below and above[-1] == "switch" and below[0] == "switch":
            return True
    return False


def find_updates_sh():
    here = os.path.dirname(os.path.realpath(__file__))
    candidate = os.path.normpath(os.path.join(here, "..", "waybar", "updates.sh"))
    if os.path.isfile(candidate):
        return candidate
    cfg = os.path.join(config_home(), "waybar", "updates.sh")
    return cfg if os.path.isfile(cfg) else None


def create_askpass_wrapper(script_path=None, env=None, ipc_socket=None):
    """Create a private 0700 executable SUDO_ASKPASS wrapper preserving display env vars.

    sudo's env_reset can strip WAYLAND_DISPLAY/DISPLAY before invoking SUDO_ASKPASS, so
    we bake the non-secret display environment variables into a private 0700 wrapper.
    When ipc_socket is provided, the wrapper routes SUDO_ASKPASS back into the running
    updater window via --askpass-ipc over a 0600 Unix domain socket; otherwise it uses
    the standalone --askpass dialog. Passwords are never logged or written to disk.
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
    if ipc_socket:
        lines.append(f"export DEMIARCH_ASKPASS_SOCKET={shlex.quote(ipc_socket)}")
        lines.append(f'exec {py} {shlex.quote(target)} --askpass-ipc "$@"')
    else:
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


class AskpassIpcServer:
    """Private 0700/0600 Unix domain socket server for inline SUDO_ASKPASS prompts.

    Passwords travel strictly over the local 0600 Unix socket in memory and are never
    written to disk, environment variables, argv, or logs.
    """

    def __init__(self, on_request):
        self._on_request = on_request
        self._lock = threading.Lock()
        self._closed = False
        self._active_cancel = None
        self.tmp_dir = tempfile.mkdtemp(prefix="demiarch-askpass-ipc-")
        os.chmod(self.tmp_dir, 0o700)
        self.socket_path = os.path.join(self.tmp_dir, "askpass.sock")
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.socket_path)
        os.chmod(self.socket_path, 0o600)
        self._sock.listen(4)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._closed:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._handle_conn(conn)

    def _handle_conn(self, conn):
        try:
            conn.settimeout(5.0)
            chunks = []
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data or sum(len(c) for c in chunks) > 16384:
                    break
            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            prompt = ""
            if raw:
                try:
                    req = json.loads(raw.splitlines()[0])
                    if isinstance(req, dict):
                        prompt = str(req.get("prompt") or "")
                except ValueError:
                    prompt = ""

            done = threading.Event()
            reply = {"ok": False, "password": ""}
            answered = {"flag": False}

            def _respond(ok, password=""):
                with self._lock:
                    if answered["flag"]:
                        return
                    answered["flag"] = True
                    reply["ok"] = bool(ok)
                    reply["password"] = str(password) if ok else ""
                    if self._active_cancel is _cancel_waiter:
                        self._active_cancel = None
                done.set()

            def _cancel_waiter():
                _respond(False, "")

            with self._lock:
                if self._closed:
                    _respond(False, "")
                else:
                    self._active_cancel = _cancel_waiter

            if not done.is_set():
                try:
                    self._on_request(prompt, _respond)
                except Exception:
                    _respond(False, "")

            while not done.wait(0.1):
                if self._closed:
                    _respond(False, "")
                    break

            payload = json.dumps({
                "ok": bool(reply["ok"]),
                "password": reply["password"] if reply["ok"] else "",
            }) + "\n"
            reply["password"] = ""
            conn.sendall(payload.encode("utf-8"))
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        with self._lock:
            self._closed = True
            cancel = self._active_cancel
            self._active_cancel = None
        if cancel is not None:
            try:
                cancel()
            except Exception:
                pass
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        try:
            if self.socket_path and os.path.exists(self.socket_path):
                os.unlink(self.socket_path)
            if self.tmp_dir and os.path.isdir(self.tmp_dir):
                os.rmdir(self.tmp_dir)
        except OSError:
            pass


def run_askpass_ipc(socket_path, prompt_text=None):
    """SUDO_ASKPASS IPC client: request password from the running updater window."""
    if not socket_path:
        return 1
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(300.0)
            s.connect(socket_path)
            req = json.dumps({"prompt": prompt_text or ""}) + "\n"
            s.sendall(req.encode("utf-8"))
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                data = s.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data:
                    break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return 1
        resp = json.loads(raw.splitlines()[0])
        if isinstance(resp, dict) and resp.get("ok"):
            sys.stdout.write(str(resp.get("password", "")) + "\n")
            sys.stdout.flush()
            return 0
    except (OSError, ValueError):
        return 1
    return 1


_NOTIFY_SHIM_BODY = """#!{py}
import json, os, sys

capture = os.environ.get("DEMIARCH_NOTIFY_CAPTURE", "")
args = sys.argv[1:]
urgency = "normal"
positional = []
i = 0
take_value = {{
    "-u", "--urgency", "-t", "--expire-time", "-a", "--app-name",
    "-i", "--icon", "-c", "--category", "-h", "--hint",
    "-A", "--action", "-r", "--replace-id",
}}
while i < len(args):
    a = args[i]
    if a == "--":
        positional.extend(args[i + 1:])
        break
    if a in ("-u", "--urgency") and i + 1 < len(args):
        urgency = args[i + 1]
        i += 2
        continue
    if a.startswith("--urgency="):
        urgency = a.split("=", 1)[1]
        i += 1
        continue
    if a in take_value and i + 1 < len(args):
        i += 2
        continue
    if a.startswith("-"):
        i += 1
        continue
    positional.append(a)
    i += 1

summary = positional[0] if len(positional) >= 1 else ""
body = positional[1] if len(positional) >= 2 else ""
if capture and (summary or body):
    try:
        with open(capture, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({{"urgency": urgency, "summary": summary, "body": body}}) + "\\n")
    except OSError:
        pass
sys.exit(0)
"""


def create_notify_shim():
    """Create a private 0700 PATH shim that suppresses external notify-send during GUI updates."""
    tmp_dir = tempfile.mkdtemp(prefix="demiarch-notify-shim-")
    os.chmod(tmp_dir, 0o700)
    capture_path = os.path.join(tmp_dir, "captured.jsonl")
    with open(capture_path, "w", encoding="utf-8"):
        pass
    os.chmod(capture_path, 0o600)
    shim_path = os.path.join(tmp_dir, "notify-send")
    py = sys.executable or "/usr/bin/python3"
    with open(shim_path, "w", encoding="utf-8") as fh:
        fh.write(_NOTIFY_SHIM_BODY.format(py=py))
    os.chmod(shim_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    return tmp_dir, capture_path


def read_captured_notifications(capture_path):
    """Read notifications captured by the GUI notify-send shim."""
    if not capture_path or not os.path.isfile(capture_path):
        return []
    out = []
    try:
        with open(capture_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        out.append(obj)
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def cleanup_notify_shim(shim_dir):
    if not shim_dir:
        return
    try:
        for name in ("notify-send", "captured.jsonl"):
            p = os.path.join(shim_dir, name)
            if os.path.exists(p):
                os.unlink(p)
        if os.path.basename(shim_dir).startswith("demiarch-notify-shim-") and os.path.isdir(shim_dir):
            os.rmdir(shim_dir)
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
    rows = summarize_pending_updates(cache, state=state, channel=channel, installed_version=installed_ver)
    return {
        "channel": channel,
        "channel_line": ch_line,
        "build_line": build_line,
        "rows": rows,
        "installed_version": installed_ver,
        "available_version": avail_ver,
        "installed_drift": installed_drift or "",
        "available_drift": avail_drift or "",
        "installed_commit": state.get("DEMIARCH_COMMIT") or "",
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


def _tooltip_border_css(palette):
    """Tooltip colors plus the chosen border width, radius and color (#493)."""
    base = (
        "\ntooltip {\n"
        "  background-color: " + palette["container"] + ";\n"
        "  color: " + palette["text"] + ";\n"
        "}\n"
    )
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    dg = _import_demiarch_gtk()
    if dg is not None and hasattr(dg, "tooltip_border_css"):
        borders = dg.tooltip_border_css(primary=palette["primary"])
    else:
        borders = (
            "tooltip {\n"
            "  background-color: " + palette["container"] + ";\n"
            "}\n"
            "tooltip.background {\n"
            "  border: 3px solid " + palette["primary"] + ";\n"
            "  border-radius: 7px;\n"
            "}\n"
        )
    return base + borders + "\ntooltip label {\n  color: " + palette["text"] + ";\n}\n"


def _apply_css(Gdk, Gtk, palette):
    provider = Gtk.CssProvider()
    css = UPDATER_CSS.format(**palette) + _tooltip_border_css(palette)
    provider.load_from_data(css.encode("utf-8"))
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
        # Explicit hold from an update run or inline auth. The effective hold_open
        # also covers the channel dropdown and channel / auto-update saves (#401).
        self._hold_open = False
        self.channel_popup_open = False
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
        self.askpass_server = None
        self.notify_shim_dir = None
        self.notify_capture_path = None
        self.auth_active = False
        self.auth_attempt = 0
        self._auth_respond = None
        self._auth_for_auto_update = False
        # True while the Automatic updates inline prompt owns _hold_open (#477).
        self._auto_update_hold_open = False
        self.auto_askpass_server = None
        self.pre_update_status = None
        self.applied_transition = None
        self.post_notices = None
        self.pulse_source = None
        self.log_expanded = False
        self.full_log_chunks = []
        self.current_stage = "Preparing update…"
        self.sock = None
        self.sock_path = None
        self.sock_watch = None

        self.status_data = status_data or collect_initial_status()

        Gtk = self.Gtk
        self._placer = None
        self._placement_guard_until = 0.0
        self._pointer_inside = False
        self._pointer_entered = False
        self._leave_close_source = None
        self._close_fading = False
        self._dg = _import_demiarch_gtk() if self.anchor != "center" else None
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_title("demiArch Updater")
        if self.anchor != "center" and self._dg is not None and hasattr(self._dg, "panel_window_class"):
            self._panel_class = self._dg.panel_window_class(self.anchor)
            self._dg.set_window_class(self._panel_class)
            self.win.set_wmclass(self._panel_class, self._panel_class)
        else:
            self._panel_class = "demiarch-updater"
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

        self.win.add_events(
            self.Gdk.EventMask.ENTER_NOTIFY_MASK | self.Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.win.connect("enter-notify-event", self._on_pointer_enter)
        self.win.connect("leave-notify-event", self._on_pointer_leave)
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
        self.channel_label = Gtk.Label(label="Channel: main")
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

        # Update channel card (#401): a dropdown, so it is a different control from the
        # Automatic updates switch in the card below it. The choice is saved through
        # "demiarch channel set" on a background thread.
        ch_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        ch_card.get_style_context().add_class("demiarch-updater-card")
        ch_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        ch_texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        ch_title = Gtk.Label(label="Update channel")
        ch_title.set_xalign(0.0)
        ch_title.get_style_context().add_class("demiarch-updater-section-title")
        ch_texts.pack_start(ch_title, False, False, 0)
        self.channel_detail = Gtk.Label(label="")
        self.channel_detail.set_xalign(0.0)
        self.channel_detail.set_line_wrap(True)
        self.channel_detail.set_max_width_chars(44)
        self.channel_detail.get_style_context().add_class("demiarch-updater-identity-line")
        ch_texts.pack_start(self.channel_detail, False, False, 0)
        ch_row.pack_start(ch_texts, True, True, 0)
        self.channel_combo = Gtk.ComboBoxText()
        self.channel_combo.set_valign(Gtk.Align.CENTER)
        self.channel_combo.get_style_context().add_class("demiarch-updater-channel")
        self.channel_combo.set_tooltip_text("Which demiArch branch updates follow")
        ch_row.pack_end(self.channel_combo, False, False, 0)
        ch_card.pack_start(ch_row, False, False, 0)
        box.pack_start(ch_card, False, False, 0)
        self.channel_card = ch_card
        self.channel_loading = True
        self.channel_busy = False
        self._sync_channel_combo()
        self.channel_combo.connect("changed", self._on_channel_changed)
        # The dropdown popup can take focus from a corner updater on Wayland (#401).
        self.channel_combo.connect("notify::popup-shown", self._on_channel_popup_shown)

        # Automatic updates card (#390): off by default. The switch sits in the card's only
        # row; the cards above and below it have no switch.
        auto_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        auto_card.get_style_context().add_class("demiarch-updater-card")
        auto_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        auto_texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        auto_title = Gtk.Label(label="Automatic updates")
        auto_title.set_xalign(0.0)
        auto_title.get_style_context().add_class("demiarch-updater-section-title")
        auto_texts.pack_start(auto_title, False, False, 0)
        self.auto_update_detail = Gtk.Label(
            label="Run system and demiArch updates in the background once a day. Off by default."
        )
        self.auto_update_detail.set_xalign(0.0)
        self.auto_update_detail.set_line_wrap(True)
        # Wrap instead of widening the window past UPDATER_WIDTH.
        self.auto_update_detail.set_max_width_chars(44)
        self.auto_update_detail.get_style_context().add_class("demiarch-updater-identity-line")
        auto_texts.pack_start(self.auto_update_detail, False, False, 0)
        auto_row.pack_start(auto_texts, True, True, 0)
        self.auto_update_switch = Gtk.Switch()
        self.auto_update_switch.set_valign(Gtk.Align.CENTER)
        self.auto_update_switch.set_tooltip_text("Automatic updates (off by default)")
        auto_row.pack_end(self.auto_update_switch, False, False, 0)
        auto_card.pack_start(auto_row, False, False, 0)
        box.pack_start(auto_card, False, False, 0)
        self.auto_update_card = auto_card
        self.auto_update_loading = True
        self.auto_update_busy = False
        self._sync_auto_update_switch()
        self.auto_update_switch.connect("state-set", self._on_auto_update_switch)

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

        self.initial_box = box
        self.stack.add_named(box, "initial")

    def _sync_auto_update_switch(self):
        status = read_auto_update_status()
        self.auto_update_loading = True
        self.auto_update_switch.set_active(status["auto_update"] == "on")
        self.auto_update_loading = False
        if status["auto_update"] == "on":
            custom = auto_update_custom_schedule()
            self.auto_update_detail.set_text(
                f"On: system and demiArch updates run in the background {custom}."
                if custom else "On: system and demiArch updates run in the background once a day."
            )
        else:
            custom = auto_update_custom_schedule()
            if custom:
                self.auto_update_detail.set_text(
                    f"Run system and demiArch updates in the background {custom}. Off by default."
                )
        return status

    def _on_auto_update_switch(self, _switch, state):
        if self.auto_update_loading:
            return False
        if self.auto_update_busy:
            return True
        if self.channel_busy or self.auth_active or self.state != "initial":
            return True
        want = "on" if state else "off"
        self.auto_update_busy = True
        self._sync_hold_open()
        self.auto_update_switch.set_sensitive(False)
        env = dict(os.environ)
        created_askpass = False
        # Ask for the sudo password inline in this window, the same way a normal
        # update does (#477), instead of opening the separate --askpass dialog.
        if not env.get("SUDO_ASKPASS"):
            self.auto_askpass_server = AskpassIpcServer(
                lambda prompt, respond: self.GLib.idle_add(
                    self._show_auto_update_auth, prompt, respond
                )
            )
            self.auto_askpass_wrapper = create_askpass_wrapper(
                __file__, env, ipc_socket=self.auto_askpass_server.socket_path
            )
            env["SUDO_ASKPASS"] = self.auto_askpass_wrapper
            created_askpass = True

        def worker():
            rc = 1
            err = ""
            try:
                res = subprocess.run(
                    [find_demiarch_cmd(), "auto-update", "enable" if want == "on" else "disable"],
                    capture_output=True, text=True, timeout=300, env=env,
                    stdin=subprocess.DEVNULL,
                )
                rc = res.returncode
                lines = (res.stderr or "").strip().splitlines() or (res.stdout or "").strip().splitlines()
                err = lines[-1] if lines else ""
            except (OSError, subprocess.SubprocessError) as exc:
                err = str(exc)
            self.GLib.idle_add(self._finish_auto_update_switch, want, rc, err, created_askpass)

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _close_auto_askpass(self):
        server = getattr(self, "auto_askpass_server", None)
        if server is not None:
            server.close()
            self.auto_askpass_server = None

    def _finish_auto_update_switch(self, want, rc, err, created_askpass):
        if created_askpass:
            self._close_auto_askpass()
            cleanup_askpass_wrapper(getattr(self, "auto_askpass_wrapper", None))
            self.auto_askpass_wrapper = None
        if getattr(self, "_auth_for_auto_update", False):
            self._auth_for_auto_update = False
            self._hide_inline_auth()
            self.auth_attempt = 0
            if self.state == "initial":
                self._set_pill("Ready")
        self.auto_update_busy = False
        if self._auto_update_hold_open:
            self._auto_update_hold_open = False
            if self.state != "running":
                self._hold_open = False
        self._sync_hold_open()
        self.auto_update_switch.set_sensitive(True)
        status = self._sync_auto_update_switch()
        if rc == 0 and status["auto_update"] == want:
            custom = auto_update_custom_schedule()
            if custom:
                self.auto_update_detail.set_text(
                    f"On: system and demiArch updates run in the background {custom}."
                    if want == "on"
                    else f"Run system and demiArch updates in the background {custom}. Off by default."
                )
            else:
                self.auto_update_detail.set_text(
                    "On: system and demiArch updates run in the background once a day."
                    if want == "on"
                    else "Run system and demiArch updates in the background once a day. Off by default."
                )
        else:
            detail = f": {strip_ansi(err)}" if err else ""
            self.auto_update_detail.set_text(f"Automatic updates were not changed{detail}")
        return False

    def _sync_channel_combo(self):
        """Show the saved channel in the dropdown without starting a switch."""
        current = read_saved_channel()
        self.channel_loading = True
        self.channel_combo.remove_all()
        for name in channel_choices(current):
            self.channel_combo.append(name, channel_choice_label(name))
        self.channel_combo.set_active_id(current)
        self.channel_loading = False
        self.channel_current = current
        self.channel_detail.set_text(channel_detail_text(current))
        return current

    def _set_channel_controls_sensitive(self, sensitive):
        self.channel_combo.set_sensitive(sensitive)
        self.update_btn.set_sensitive(sensitive)

    def _on_channel_popup_shown(self, combo, _pspec=None):
        self.channel_popup_open = bool(combo.get_property("popup-shown"))
        self._sync_hold_open()

    def _on_channel_changed(self, combo):
        if self.channel_loading:
            return
        target = combo.get_active_id()
        if not target or target == self.channel_current:
            return
        if self.channel_busy or self.auto_update_busy or self.state != "initial":
            self._sync_channel_combo()
            return
        self.channel_busy = True
        # Hold before the popup finishes closing, so releasing the popup hold
        # cannot drop hold_open while the channel save (and its askpass) runs.
        self._sync_hold_open()
        self._set_channel_controls_sensitive(False)
        self.auto_update_switch.set_sensitive(False)
        self.channel_detail.set_text(f"Switching update channel to {channel_choice_label(target)}…")
        env = dict(os.environ)
        created_askpass = False
        if not env.get("SUDO_ASKPASS"):
            self.channel_askpass_wrapper = create_askpass_wrapper(__file__, env)
            env["SUDO_ASKPASS"] = self.channel_askpass_wrapper
            created_askpass = True

        def worker():
            rc = 1
            err = ""
            try:
                res = subprocess.run(
                    [find_demiarch_cmd(), "channel", "set", target],
                    capture_output=True, text=True, timeout=300, env=env,
                    stdin=subprocess.DEVNULL,
                )
                rc = res.returncode
                lines = (res.stderr or "").strip().splitlines() or (res.stdout or "").strip().splitlines()
                err = lines[-1] if lines else ""
            except (OSError, subprocess.SubprocessError) as exc:
                err = str(exc)
            if rc == 0 and self.refresh_cmd:
                # Recount pending updates for the new channel; the cache is rewritten in place.
                try:
                    subprocess.run(
                        self.refresh_cmd, capture_output=True, timeout=300,
                        stdin=subprocess.DEVNULL,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass
            self.GLib.idle_add(self._finish_channel_switch, target, rc, err, created_askpass)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_channel_switch(self, target, rc, err, created_askpass):
        if created_askpass:
            cleanup_askpass_wrapper(getattr(self, "channel_askpass_wrapper", None))
            self.channel_askpass_wrapper = None
        self.channel_busy = False
        self._sync_hold_open()
        self._set_channel_controls_sensitive(True)
        if not self.auto_update_busy:
            self.auto_update_switch.set_sensitive(True)
        current = self._sync_channel_combo()
        # Refresh the channel line, build line, and pending updates for the saved channel.
        self.status_data = collect_initial_status()
        if self.state == "initial":
            self._populate_initial_status(self.status_data)
            self._kickoff_async_drift_check()
        if rc == 0 and current == target:
            self.channel_detail.set_text(
                f"Switched to {channel_choice_label(target)}. " + channel_detail_text(target)
            )
        else:
            detail = f": {strip_ansi(err)}" if err else ""
            self.channel_detail.set_text(f"The update channel was not changed{detail}")
        return False

    def _build_active_view(self):
        """Shared container for running + completion views (with collapsible log)."""
        Gtk = self.Gtk
        Pango = self.Pango
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        # Running progress container
        self.progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.progress_box.get_style_context().add_class("demiarch-updater-card")
        self.stage_label = Gtk.Label(label="Preparing update…")
        self.stage_label.set_xalign(0.0)
        self.stage_label.get_style_context().add_class("demiarch-updater-stage")
        self.active_transition_label = Gtk.Label(label="")
        self.active_transition_label.set_xalign(0.0)
        self.active_transition_label.get_style_context().add_class("demiarch-updater-row-detail")
        self.active_transition_label.set_no_show_all(True)
        self.active_transition_label.set_visible(False)
        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.get_style_context().add_class("demiarch-updater-progress")
        self.progress_box.pack_start(self.stage_label, False, False, 0)
        self.progress_box.pack_start(self.active_transition_label, False, False, 0)
        self.progress_box.pack_start(self.progress_bar, False, False, 0)
        box.pack_start(self.progress_box, False, False, 0)

        # Inline administrator password prompt card (replaces external askpass popup)
        self.auth_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.auth_box.get_style_context().add_class("demiarch-updater-auth-card")
        self.auth_box.set_no_show_all(True)
        self.auth_box.set_visible(False)

        auth_hdr = Gtk.Label(label="Administrator Password Required")
        auth_hdr.set_xalign(0.0)
        auth_hdr.get_style_context().add_class("demiarch-updater-section-title")
        self.auth_box.pack_start(auth_hdr, False, False, 0)

        self.auth_prompt_label = Gtk.Label(
            label="Enter your password to authorize the update:"
        )
        self.auth_prompt_label.set_xalign(0.0)
        self.auth_prompt_label.set_line_wrap(True)
        self.auth_prompt_label.set_max_width_chars(56)
        self.auth_prompt_label.get_style_context().add_class("demiarch-updater-row-label")
        self.auth_box.pack_start(self.auth_prompt_label, False, False, 0)

        self.auth_entry = Gtk.Entry()
        self.auth_entry.set_visibility(False)
        self.auth_entry.set_invisible_char("•")
        self.auth_entry.set_placeholder_text("Password")
        self.auth_entry.get_style_context().add_class("demiarch-updater-entry")
        self.auth_entry.connect("activate", lambda *_: self._submit_inline_auth())
        self.auth_box.pack_start(self.auth_entry, False, False, 0)

        self.auth_error_label = Gtk.Label(label="")
        self.auth_error_label.set_xalign(0.0)
        self.auth_error_label.set_line_wrap(True)
        self.auth_error_label.get_style_context().add_class("demiarch-updater-auth-error")
        self.auth_error_label.set_no_show_all(True)
        self.auth_error_label.set_visible(False)
        self.auth_box.pack_start(self.auth_error_label, False, False, 0)

        auth_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        auth_actions.set_halign(Gtk.Align.END)
        self.auth_cancel_btn = Gtk.Button(label="Cancel")
        self.auth_cancel_btn.get_style_context().add_class("demiarch-updater-btn")
        self.auth_cancel_btn.connect("clicked", lambda *_: self._cancel_inline_auth())
        self.auth_submit_btn = Gtk.Button(label="Authenticate")
        self.auth_submit_btn.get_style_context().add_class("demiarch-updater-btn")
        self.auth_submit_btn.get_style_context().add_class("primary")
        self.auth_submit_btn.connect("clicked", lambda *_: self._submit_inline_auth())
        auth_actions.pack_start(self.auth_cancel_btn, False, False, 0)
        auth_actions.pack_start(self.auth_submit_btn, False, False, 0)
        self.auth_box.pack_start(auth_actions, False, False, 0)
        box.pack_start(self.auth_box, False, False, 0)

        # Completion status banner (hidden while running)
        self.banner_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.banner_box.get_style_context().add_class("demiarch-updater-banner")
        self.banner_title = Gtk.Label(label="")
        self.banner_title.set_xalign(0.0)
        self.banner_title.get_style_context().add_class("demiarch-updater-banner-title")
        self.transition_label = Gtk.Label(label="")
        self.transition_label.set_xalign(0.0)
        self.transition_label.get_style_context().add_class("demiarch-updater-transition")
        self.transition_label.set_no_show_all(True)
        self.transition_label.set_visible(False)
        self.banner_body = Gtk.Label(label="")
        self.banner_body.set_xalign(0.0)
        self.banner_body.set_line_wrap(True)
        self.banner_body.set_max_width_chars(62)
        self.banner_body.get_style_context().add_class("demiarch-updater-banner-body")
        self.banner_box.pack_start(self.banner_title, False, False, 0)
        self.banner_box.pack_start(self.transition_label, False, False, 0)
        self.banner_box.pack_start(self.banner_body, False, False, 0)
        box.pack_start(self.banner_box, False, False, 0)

        # In-window update notices card (relog/reboot reasons & captured notifications)
        self.notice_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.notice_box.get_style_context().add_class("demiarch-updater-notice")
        self.notice_box.set_no_show_all(True)
        self.notice_box.set_visible(False)
        self.notice_title = Gtk.Label(label="")
        self.notice_title.set_xalign(0.0)
        self.notice_title.get_style_context().add_class("demiarch-updater-notice-title")
        self.notice_items_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.notice_box.pack_start(self.notice_title, False, False, 0)
        self.notice_box.pack_start(self.notice_items_box, False, False, 0)
        box.pack_start(self.notice_box, False, False, 0)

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

        self.active_box = box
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

    def _guard_placement(self):
        guard = getattr(self._dg, "PANEL_PLACEMENT_GUARD_SEC", 0.35) if self._dg else 0.35
        self._placement_guard_until = time.monotonic() + guard
        self.GLib.timeout_add(int(guard * 1000) + 20, self._close_if_still_unfocused)

    def _configure_anchor_placement(self):
        if self._placed:
            return
        if self.anchor == "center":
            self._placed = True
            return
        # Anchored bar updater uses the shared floating Hyprland-window panel path (#536).
        dg = self._dg or _import_demiarch_gtk()
        self._dg = dg
        self._using_layer_shell = False
        if dg is not None and hasattr(dg, "FloatingPopupPlacer"):
            if hasattr(dg, "close_other_bar_panel"):
                dg.close_other_bar_panel("updater")
            if hasattr(dg, "write_panel_pid"):
                dg.write_panel_pid("updater")
            self._placer = dg.FloatingPopupPlacer(
                self.win, self.anchor, self._panel_class,
                on_guard=self._guard_placement,
            )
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

    def _place_auth_box(self, where):
        """Keep the one inline password card on the page that is showing.

        It lives under the progress card on the active page for an update. While an
        Automatic updates toggle waits for the password (#477), it moves under the
        Automatic updates card on the initial page, then goes back.
        """
        parent = self.auth_box.get_parent()
        if where == "initial":
            target, anchor = self.initial_box, self.auto_update_card
        else:
            target, anchor = self.active_box, self.progress_box
        if parent is not target:
            if parent is not None:
                parent.remove(self.auth_box)
            target.pack_start(self.auth_box, False, False, 0)
        children = target.get_children()
        # The window may already be destroyed (closed while the prompt was open);
        # then there is nothing left to order.
        if anchor in children and self.auth_box in children:
            target.reorder_child(self.auth_box, children.index(anchor) + 1)

    def _show_auto_update_auth(self, prompt_text, respond_fn):
        """Inline password prompt for an Automatic updates toggle (#477)."""
        if self._closed or not self.auto_update_busy:
            respond_fn(False, "")
            return False
        self._auth_for_auto_update = True
        # Remember whether this prompt is the one that takes the hold, so the
        # toggle can release it afterwards without dropping a hold an update set.
        if not self._hold_open:
            self._auto_update_hold_open = True
        self._place_auth_box("initial")
        msg = (prompt_text or "").strip() or "Enter your password to change automatic updates:"
        return self._show_inline_auth(msg, respond_fn)

    def _show_inline_auth(self, prompt_text, respond_fn):
        """Show the embedded administrator password prompt inside the updater window."""
        self.auth_active = True
        self.auth_attempt += 1
        self._auth_respond = respond_fn
        self.set_hold_open(True)

        msg = (prompt_text or "").strip() or "Enter your password to authorize the update:"
        self.auth_prompt_label.set_text(msg)
        self.auth_entry.set_text("")
        if self.auth_attempt > 1:
            self.auth_error_label.set_text("Incorrect password — please try again.")
            self.auth_error_label.set_no_show_all(False)
            self.auth_error_label.set_visible(True)
        else:
            self.auth_error_label.set_text("")
            self.auth_error_label.set_visible(False)
            self.auth_error_label.set_no_show_all(True)

        self.stage_label.set_text("Waiting for administrator password…")
        self._set_pill("Auth required")
        self.auth_box.set_no_show_all(False)
        self.auth_box.set_visible(True)
        self.auth_box.show_all()
        if self.auth_attempt <= 1:
            self.auth_error_label.set_visible(False)
        self._sync_window_geometry()
        self.win.present()
        self.auth_entry.grab_focus()
        return False

    def _hide_inline_auth(self):
        self.auth_active = False
        self._auth_respond = None
        self.auth_entry.set_text("")
        self.auth_error_label.set_text("")
        self.auth_error_label.set_visible(False)
        self.auth_error_label.set_no_show_all(True)
        self.auth_box.set_visible(False)
        self.auth_box.set_no_show_all(True)
        # Between a wrong password and sudo's next prompt the card stays on the
        # initial page; it goes back to the update page once the toggle is done.
        if not getattr(self, "_auth_for_auto_update", False) or not self.auto_update_busy:
            self._auth_for_auto_update = False
            self._place_auth_box("active")
        self._sync_window_geometry()

    def _submit_inline_auth(self):
        if not self.auth_active:
            return
        pw = self.auth_entry.get_text()
        self.auth_entry.set_text("")
        if not pw:
            self.auth_error_label.set_text("Enter your password or press Cancel.")
            self.auth_error_label.set_no_show_all(False)
            self.auth_error_label.set_visible(True)
            self.auth_entry.grab_focus()
            return
        respond = self._auth_respond
        auto = getattr(self, "_auth_for_auto_update", False)
        self._hide_inline_auth()
        self.stage_label.set_text("Authenticating…")
        self._set_pill("Authenticating…" if auto else "Updating…")
        if respond is not None:
            respond(True, pw)

    def _cancel_inline_auth(self):
        if not self.auth_active:
            return
        respond = self._auth_respond
        self._hide_inline_auth()
        self.stage_label.set_text("Authentication cancelled")
        if respond is not None:
            respond(False, "")

    def _render_notice_card(self, notices):
        """Render in-window update notices (relog/reboot reasons + captured notifications)."""
        Gtk = self.Gtk
        for child in list(self.notice_items_box.get_children()):
            self.notice_items_box.remove(child)

        ctx = self.notice_box.get_style_context()
        for c in ("warning", "danger", "info"):
            ctx.remove_class(c)

        items = []
        title = ""
        style = "info"

        if notices["needs_reboot"]:
            title = "Restart required"
            style = "danger"
            for r in notices["reboot_reasons"]:
                items.append(f"• {r}")
            if not notices["reboot_reasons"]:
                items.append("• A reboot is needed so the system does not keep running mismatched versions.")
        if notices["needs_logout"]:
            if not title:
                title = "Log out and back in required"
                style = "warning"
            else:
                title = "Restart or log out required"
            for r in notices["relog_reasons"]:
                items.append(f"• {r}")
            if not notices["relog_reasons"]:
                items.append("• Log out and back in so the running session picks up the updated desktop.")

        for extra in notices["extra_notices"]:
            if not title:
                title = extra["summary"] or "Update notice"
                style = "danger" if extra["urgency"] == "critical" else "info"
                if extra["body"]:
                    items.append(f"• {extra['body']}")
            else:
                line = f"{extra['summary']}: {extra['body']}" if extra["summary"] and extra["body"] else (extra["summary"] or extra["body"])
                if line:
                    items.append(f"• {line}")

        if not title and not items:
            self.notice_box.set_visible(False)
            self.notice_box.set_no_show_all(True)
            return

        ctx.add_class(style)
        self.notice_title.set_text(title)
        for text in items:
            lbl = Gtk.Label(label=text)
            lbl.set_xalign(0.0)
            lbl.set_line_wrap(True)
            lbl.set_max_width_chars(62)
            lbl.get_style_context().add_class("demiarch-updater-notice-item")
            self.notice_items_box.pack_start(lbl, False, False, 0)

        self.notice_box.set_no_show_all(False)
        self.notice_box.set_visible(True)
        self.notice_box.show_all()

    def _enter_running_view(self):
        self.state = "running"
        self.needs_logout = False
        self.needs_reboot = False
        self.auth_attempt = 0
        self.pre_update_status = dict(self.status_data) if isinstance(self.status_data, dict) else {}
        self.set_hold_open(True)
        self.subtitle_label.set_text("Applying updates — window will stay open when finished")
        self._set_pill("Updating…")
        self.close_x_btn.set_sensitive(False)
        self.stack.set_visible_child_name("active")
        self.progress_box.set_visible(True)
        self.progress_box.set_no_show_all(False)
        build_line = (self.pre_update_status.get("build_line") or "").replace(" > ", " -> ")
        if build_line and "?" not in build_line:
            self.active_transition_label.set_text(build_line)
            self.active_transition_label.set_no_show_all(False)
            self.active_transition_label.set_visible(True)
        else:
            self.active_transition_label.set_visible(False)
            self.active_transition_label.set_no_show_all(True)
        self._hide_inline_auth()
        self.banner_box.set_visible(False)
        self.banner_box.set_no_show_all(True)
        self.notice_box.set_visible(False)
        self.notice_box.set_no_show_all(True)
        self.completion_actions.set_visible(False)
        self.completion_actions.set_no_show_all(True)
        self._apply_completion_button_visibility()
        self.action_feedback.set_visible(False)
        self.action_feedback.set_no_show_all(True)
        self.set_log_expanded(False)
        self._start_pulse()

    def enter_completion_view(self, exit_code, captured_notifications=None, post_status=None):
        """Transition to success, up-to-date, or error state. Never auto-closes."""
        self._stop_pulse()
        self._hide_inline_auth()
        self.close_x_btn.set_sensitive(True)
        self.progress_box.set_visible(False)
        self.progress_box.set_no_show_all(True)

        ctx = self.banner_box.get_style_context()
        for c in ("success", "up-to-date", "error"):
            ctx.remove_class(c)

        log_text = "".join(self.full_log_chunks)
        notices = parse_post_update_notices(log_text, captured_notifications=captured_notifications)
        self.post_notices = notices
        self.needs_logout = bool(notices["needs_logout"])
        self.needs_reboot = bool(notices["needs_reboot"])

        up_to_date = detect_up_to_date(log_text, exit_code)
        if post_status is None and not self.preview_state:
            try:
                post_status = collect_initial_status()
            except Exception:
                post_status = None
        transition = parse_applied_transition(
            log_text,
            pre_status=self.pre_update_status or self.status_data,
            post_status=post_status,
            up_to_date=up_to_date,
            exit_code=exit_code,
        )
        self.applied_transition = transition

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
        elif up_to_date:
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
                    "Review the notice below to finish applying the update."
                )
            elif self.needs_reboot:
                body = (
                    "demiArch and system packages have been updated. "
                    "A reboot is required to finish applying the update."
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

        if transition.get("label"):
            self.transition_label.set_text(transition["label"])
            self.transition_label.set_no_show_all(False)
            self.transition_label.set_visible(True)
        else:
            self.transition_label.set_text("")
            self.transition_label.set_visible(False)
            self.transition_label.set_no_show_all(True)

        self.banner_box.set_no_show_all(False)
        self.banner_box.set_visible(True)
        self.banner_box.show_all()
        if not transition.get("label"):
            self.transition_label.set_visible(False)
        self._render_notice_card(notices)
        self._apply_completion_button_visibility()
        self.completion_actions.set_no_show_all(False)
        self.completion_actions.set_visible(True)
        self.completion_actions.show_all()
        self.set_hold_open(False)
        self._sync_window_geometry()

    def start_update(self):
        if self.state != "initial":
            return
        if self.channel_busy or self.auto_update_busy:
            return
        self._enter_running_view()
        self.append_log(f"$ {' '.join(self.update_cmd)}\n")

        env = dict(os.environ)
        env["NO_COLOR"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["DEMIARCH_UPDATER_GUI"] = "1"
        env["DEMIARCH_NO_DESKTOP_NOTIFY"] = "1"

        # Suppress external notify-send popups while running inside the GUI updater
        self.notify_shim_dir, self.notify_capture_path = create_notify_shim()
        env["DEMIARCH_NOTIFY_CAPTURE"] = self.notify_capture_path
        env["PATH"] = f"{self.notify_shim_dir}:{env.get('PATH', '')}"

        if not env.get("SUDO_ASKPASS"):
            self.askpass_server = AskpassIpcServer(
                lambda prompt, respond: self.GLib.idle_add(
                    self._show_inline_auth, prompt, respond
                )
            )
            self.askpass_wrapper = create_askpass_wrapper(
                __file__, env, ipc_socket=self.askpass_server.socket_path
            )
            env["SUDO_ASKPASS"] = self.askpass_wrapper

        def _runner():
            rc = 1
            captured = []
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
                captured = read_captured_notifications(self.notify_capture_path)
                cleanup_notify_shim(self.notify_shim_dir)
                self.notify_shim_dir = None
                self.notify_capture_path = None
                if self.askpass_server is not None:
                    self.askpass_server.close()
                    self.askpass_server = None
                cleanup_askpass_wrapper(self.askpass_wrapper)
                self.askpass_wrapper = None
                self._refresh_bar_cache_background()
                self.GLib.idle_add(self.enter_completion_view, rc, captured)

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
        if mode == "auth":
            self.pre_update_status = {
                "channel": "main",
                "installed_version": "0.1.23",
                "available_version": "0.1.24",
                "build_line": "Version: 0.1.23 > 0.1.24",
            }
            self.active_transition_label.set_text("Version: 0.1.23 -> 0.1.24")
            self.active_transition_label.set_no_show_all(False)
            self.active_transition_label.set_visible(True)
            self._stop_pulse()
            self.progress_bar.set_fraction(0.15)
            self._show_inline_auth("[sudo] password for user:", lambda _ok, _pw="": None)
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
        if mode == "complete-notices":
            self.append_log(
                "Channel: stable\n"
                "Version: 0.1.23 > 0.1.24\n"
                "✓ demiArch updated: 0.1.23 -> 0.1.24 (a1b2c3d from v0.1.24)\n"
                "Upgrading linux (6.12.1 -> 6.12.2)...\n"
                "Upgrading hyprland (0.56.1 -> 0.57.0)...\n"
                "##################################################################\n"
                "#  RESTART REQUIRED                                              #\n"
                "#                                                                #\n"
                "#  A reboot is needed so the system does not keep running        #\n"
                "#  mismatched versions:                                          #\n"
                "#    - kernel linux 6.12.1 -> 6.12.2                             #\n"
                "#    - graphics mesa 24.3.1 -> 24.3.2                            #\n"
                "#                                                                #\n"
                "#  Restart when you are ready: Super+Escape, then Restart.       #\n"
                "##################################################################\n"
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
        if self._dg is not None and hasattr(self._dg, "_PanelBackdrop") and not self._using_layer_shell:
            return self._dg._PanelBackdrop(
                self._on_outside_click, floating=True,
                placer=self._placer, owner=self.win,
            )
        return _UpdaterBackdrop(self._on_outside_click, self.Gdk, self.Gtk)

    def _destroy_backdrop(self):
        if self._backdrop is not None:
            self._backdrop.destroy()
            self._backdrop = None

    def _cancel_focus_out_timer(self):
        if self._focus_out_source is not None:
            self.GLib.source_remove(self._focus_out_source)
            self._focus_out_source = None

    @property
    def hold_open(self):
        """True while any reason to keep a corner updater open is active.

        Reasons are independent: an update run or inline auth (set_hold_open),
        the channel dropdown popup, a channel switch, and an auto-update toggle.
        Releasing one never drops the hold while another is still active.
        """
        popup = bool(getattr(self, "channel_popup_open", False))
        combo = getattr(self, "channel_combo", None)
        if combo is not None:
            try:
                popup = popup or bool(combo.get_property("popup-shown"))
            except Exception:
                pass
        return bool(
            getattr(self, "_hold_open", False)
            or getattr(self, "channel_busy", False)
            or getattr(self, "auto_update_busy", False)
            or popup
        )

    @hold_open.setter
    def hold_open(self, hold):
        self._hold_open = bool(hold)

    def set_hold_open(self, hold):
        """Hold the panel open while an update or askpass dialog is active."""
        self._hold_open = bool(hold)
        self._sync_hold_open()

    def _backdrop_should_hide(self):
        """True when the fullscreen backdrop must be unmapped.

        The backdrop sits on the TOP layer, above normal windows, so it is hidden
        while an update, inline auth, or a channel / auto-update save can show a
        separate askpass window. The channel dropdown is an xdg_popup of the
        updater, so the backdrop stays mapped while only that popup is open and
        the background blur from the backdrop layer rule stays in place (#452).
        """
        return bool(
            getattr(self, "_hold_open", False)
            or getattr(self, "channel_busy", False)
            or getattr(self, "auto_update_busy", False)
            or self.state == "running"
            or self.auth_active
        )

    def _sync_backdrop(self):
        if self._backdrop is None:
            return
        if self._backdrop_should_hide():
            self._backdrop.hide()
        else:
            self._backdrop.show()

    def _sync_hold_open(self):
        """Apply the effective hold to a pending focus-out close and the backdrop."""
        if self.hold_open:
            self._cancel_focus_out_timer()
        self._sync_backdrop()

    def _on_outside_click(self):
        if self.hold_open or self.state == "running" or self.auth_active:
            return
        self.request_close()

    def _cancel_leave_close(self):
        src = getattr(self, "_leave_close_source", None)
        if src is not None:
            try:
                self.GLib.source_remove(src)
            except Exception:
                pass
            self._leave_close_source = None

    def _on_pointer_enter(self, _widget, event):
        if getattr(event, "detail", None) == self.Gdk.NotifyType.INFERIOR:
            return False
        self._pointer_inside = True
        self._pointer_entered = True
        self._cancel_leave_close()
        return False

    def _on_pointer_leave(self, _widget, event):
        if getattr(event, "detail", None) == self.Gdk.NotifyType.INFERIOR:
            return False
        self._pointer_inside = False
        if (self.anchor == "center" or not self._pointer_entered
                or self.hold_open or self.state == "running" or self.auth_active):
            return False
        if time.monotonic() < self._placement_guard_until:
            return False
        self._cancel_leave_close()
        delay = getattr(self._dg, "PANEL_LEAVE_CLOSE_MS", 350) if self._dg else 350
        self._leave_close_source = self.GLib.timeout_add(delay, self._close_if_pointer_left)
        return False

    def _close_if_pointer_left(self):
        self._leave_close_source = None
        if (self.anchor == "center" or self._pointer_inside
                or self.hold_open or self.state == "running" or self.auth_active):
            return False
        if time.monotonic() < self._placement_guard_until:
            return False
        if not self.win.get_mapped():
            return False
        if self._dg is not None and hasattr(self._dg, "record_panel_focus_close"):
            self._dg.record_panel_focus_close("updater")
        self.request_close()
        return False

    def _on_focus_out(self, *_args):
        if (self.anchor == "center" or self.hold_open or self.state == "running"
                or self.auth_active or time.monotonic() < self._placement_guard_until):
            return False
        self._cancel_focus_out_timer()
        self._focus_out_source = self.GLib.timeout_add(
            120, self._close_if_still_unfocused
        )
        return False

    def _close_if_still_unfocused(self):
        self._focus_out_source = None
        if self.anchor == "center" or self.hold_open or self.state == "running" or self.auth_active:
            return False
        if not self.win.has_toplevel_focus():
            self.request_close()
        return False

    def _on_win_destroy(self, *_args):
        self._cancel_leave_close()
        self._cancel_focus_out_timer()
        if self._placer is not None:
            self._placer.stop()
        if self._dg is not None and hasattr(self._dg, "clear_panel_pid"):
            self._dg.clear_panel_pid("updater")
        self._destroy_backdrop()

    def _on_key_press(self, _win, event):
        if event.keyval == self.Gdk.KEY_Escape:
            if self.auth_active:
                self._cancel_inline_auth()
                return True
            if self.state in ("initial", "complete", "up-to-date", "error"):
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
        self._stop_pulse()
        if self.askpass_server is not None:
            self.askpass_server.close()
            self.askpass_server = None
        # Closing while an Automatic updates toggle waits for the password cancels
        # that prompt, so the background command does not sit waiting (#477).
        self._close_auto_askpass()
        cleanup_askpass_wrapper(self.askpass_wrapper)
        self.askpass_wrapper = None
        cleanup_notify_shim(self.notify_shim_dir)
        self.notify_shim_dir = None
        self.notify_capture_path = None
        self._cleanup_socket()
        if self.Gtk.main_level() > 0:
            self.Gtk.main_quit()

    def show(self):
        self._configure_anchor_placement()
        if not getattr(self, "_clearance_tracked", False):
            self._clearance_tracked = True
            dg = _import_demiarch_gtk()
            if dg is not None and hasattr(dg, "track_panel_clearance"):
                # Only a corner updater moves notifications; a centred one reports nothing (#384).
                dg.track_panel_clearance(self.win, lambda: self.anchor)
        self.win.show_all()
        if self.state == "initial":
            self.stack.set_visible_child_name("initial")
        elif self.state == "running":
            self.stack.set_visible_child_name("active")
            self.progress_box.set_visible(True)
            self.auth_box.set_visible(self.auth_active)
            if self.auth_active and not self.auth_error_label.get_text():
                self.auth_error_label.set_visible(False)
            self.banner_box.set_visible(False)
            self.notice_box.set_visible(False)
            self.completion_actions.set_visible(False)
            self._apply_completion_button_visibility()
            self.action_feedback.set_visible(False)
            self.log_scroll.set_visible(self.log_expanded)
        else:
            self.stack.set_visible_child_name("active")
            self.progress_box.set_visible(False)
            self.auth_box.set_visible(False)
            self.banner_box.set_visible(True)
            if not self.transition_label.get_text():
                self.transition_label.set_visible(False)
            self.notice_box.set_visible(bool(self.notice_items_box.get_children()))
            self._apply_completion_button_visibility()
            self.completion_actions.set_visible(True)
            self.action_feedback.set_visible(False)
            self.log_scroll.set_visible(self.log_expanded)
        if self.anchor != "center":
            if self._backdrop is None:
                self._backdrop = self._create_backdrop()
            if self._placer is not None and getattr(self._placer, "_hidden_for_placement", False):
                self._backdrop.show(hidden=True)
                self._placer.add_reveal_callback(self._backdrop.reveal)
                self._placer._last_trigger = "show"
                self._placer.schedule(initial=True)
            else:
                self._sync_backdrop()
        self._sync_window_geometry()
        if self.auth_active:
            self.auth_entry.grab_focus()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Native GTK3 demiArch Updater")
    parser.add_argument("--askpass", nargs="?", const="", default=None,
                        help="Run as a GTK3 SUDO_ASKPASS dialog")
    parser.add_argument("--askpass-ipc", nargs="?", const="", default=None,
                        help="Run as an internal SUDO_ASKPASS IPC client to the updater window")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print parsed identity and pending updates without opening GTK")
    parser.add_argument("--json", action="store_true",
                        help="With --dry-run, emit JSON")
    parser.add_argument("--anchor", "--corner", dest="anchor", default=None,
                        help="Anchor corner/edge (center, southeast, northeast, southwest, northwest, north, south, east, west)")
    parser.add_argument(
        "--preview-state",
        choices=("initial", "running", "auth", "error", "complete", "complete-notices"),
        default=None,
        help="Render a specific state for visual verification",
    )
    args = parser.parse_args(argv)

    if args.askpass_ipc is not None:
        return run_askpass_ipc(
            os.environ.get("DEMIARCH_ASKPASS_SOCKET"),
            args.askpass_ipc or None,
        )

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
    # SIGTERM/SIGINT exit promptly even when the main thread is blocked, for example
    # while a Reboot or Log out command is running (#561).
    try:
        import demiarch_gtk as _dg
        _dg.install_shutdown_signals()
    except Exception:
        pass
    app.Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


