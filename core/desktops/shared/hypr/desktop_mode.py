"""Current desktop mode, shared by the MCP tools (#700).

The mode comes from the same source Settings -> Windows shows: the saved choice in
~/.local/state/demiarch/desktop-mode ("demiarch mode", the bar's mode button and Super+Alt+M
write it), else the mode the install started with, read from where ~/.config/hypr/mode.lua
points. This mirrors current_mode in windows.sh and core/tools/mode. Read-only.
"""
import os
from pathlib import Path


def _home(home):
    return Path(home) if home else Path(os.environ.get("HOME") or Path.home())


def state_file(home=None):
    state = os.environ.get("XDG_STATE_HOME") or _home(home) / ".local" / "state"
    return Path(state) / "demiarch" / "desktop-mode"


def mode_link(home=None):
    config = os.environ.get("XDG_CONFIG_HOME") or _home(home) / ".config"
    return Path(config) / "hypr" / "mode.lua"


def saved_mode(home=None):
    """The saved choice (floating or tiling), or None when there is none."""
    try:
        with open(state_file(home), encoding="utf-8", errors="replace") as handle:
            line = handle.readline()
    except OSError:
        return None
    saved = "".join(line.split())
    if saved in ("floating", "standard"):
        return "floating"
    if saved == "tiling":
        return "tiling"
    return None


def install_mode(home=None):
    """The mode the install started with, from where ~/.config/hypr/mode.lua points."""
    try:
        target = os.readlink(mode_link(home))
    except OSError:
        target = ""
    if "/desktops/tiling/" in target or "/desktops/native/" in target:
        return "tiling"
    return "floating"


def current_mode(home=None):
    """floating or tiling, as Settings -> Windows reports it."""
    return saved_mode(home) or install_mode(home)
