"""Read-only system information and desktop status for the settings MCP server."""
import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

import mcp_redact

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[2]
VENDORS = {
    "0x10de": "NVIDIA",
    "0x1002": "AMD",
    "0x8086": "Intel",
    "0x1af4": "Virtio",
    "0x1b36": "Red Hat",
    "0x1234": "QEMU",
    "0x15ad": "VMware",
    "0x80ee": "VirtualBox",
    "0x1414": "Microsoft",
}
SCHEMES = {
    "scheme-" + name for name in (
        "fruit-salad", "tonal-spot", "vibrant", "expressive", "rainbow",
        "fidelity", "content", "neutral", "monochrome")
}
COLOR_NAMES = ("primary", "secondary", "tertiary", "surface", "background",
               "on_surface", "source_color")


def read(path, limit=131072):
    return mcp_redact.read_text(path, limit).strip()


def entries(path, pattern="*"):
    try:
        return sorted(Path(path).glob(pattern))
    except OSError:
        return []


def parse(text):
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def resolution(monitor):
    width, height = number(monitor.get("width")), number(monitor.get("height"))
    if width and height:
        return f"{width}x{height}"
    return None


def unavailable(source):
    return {"available": False, "reason": f"{source} is unavailable"}


class SystemReader:
    def __init__(self, system_root="/", home=None, core=None):
        self.root = Path(system_root)
        self.home = Path(home or os.environ.get("HOME") or Path.home())
        self.core = Path(core or CORE)

    def xdg(self, variable, default):
        return Path(os.environ.get(variable) or self.home / default)

    def system_file(self, name):
        base = os.environ.get("DEMIARCH_DESTDIR")
        return Path(base or self.root) / name.lstrip("/")

    @staticmethod
    def run(argv, timeout=3):
        binary = shutil.which(argv[0])
        if not binary:
            return None
        env = dict(os.environ, LC_ALL="C")
        try:
            result = subprocess.run(
                [binary, *argv[1:]], capture_output=True, text=True, errors="replace",
                timeout=timeout, check=False, stdin=subprocess.DEVNULL, env=env)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        return result.stdout if result.returncode == 0 else None

    def state(self):
        path = os.environ.get("DEMIARCH_STATE_FILE") or self.system_file(
            "/etc/demiarch/state.conf")
        result = {}
        for line in read(path).splitlines():
            key, sep, value = line.partition("=")
            if sep and key in {"DEMIARCH_PROFILE", "DEMIARCH_CHANNEL", "DEMIARCH_VERSION"}:
                if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
                    value = value[1:-1]
                result.setdefault(key, value)
        return result

    def desktop_mode(self, state):
        mode = state.get("DEMIARCH_PROFILE", "")
        if not mode:
            try:
                target = os.readlink(self.home / ".config/hypr/mode.lua")
            except OSError:
                target = ""
            if "/desktops/floating/" in target or "/desktops/standard/" in target:
                mode = "floating"
            elif "/desktops/tiling/" in target or "/desktops/native/" in target:
                mode = "tiling"
        if mode == "standard":
            mode = "floating"
        return mode if mode in {"floating", "tiling", "none"} else None

    def hyprland_version(self):
        data = parse(self.run(["hyprctl", "version", "-j"]))
        if isinstance(data, dict):
            for key in ("version", "tag"):
                value = data.get(key)
                if isinstance(value, str) and value:
                    return value.removeprefix("v")
        output = self.run(["Hyprland", "--version"])
        if output:
            first = output.strip().splitlines()[0]
            match = re.search(r"(?<![0-9.])v?([0-9]+\.[0-9]+(?:\.[0-9]+)*)", first)
            if match:
                return match.group(1)
        return None

    def gpus(self):
        devices = []
        for device in entries(self.root / "sys/bus/pci/devices"):
            if read(device / "class", 100).startswith("0x03"):
                devices.append(device)
        seen = {os.path.realpath(device) for device in devices}
        for card in entries(self.root / "sys/class/drm", "card*"):
            if not re.fullmatch(r"card[0-9]+", card.name):
                continue
            device = card / "device"
            if device.exists() and os.path.realpath(device) not in seen:
                devices.append(device)
                seen.add(os.path.realpath(device))
        result = []
        for device in devices:
            vendor_id = read(device / "vendor", 100).lower()
            try:
                driver = Path(os.readlink(device / "driver")).name
            except OSError:
                driver = None
            result.append({
                "vendor": VENDORS.get(vendor_id, "other" if vendor_id else None),
                "driver": driver,
            })
        return result

    def monitors(self):
        for command in (["hyprctl", "monitors", "all", "-j"], ["hyprctl", "monitors", "-j"]):
            data = parse(self.run(command))
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
            if not shutil.which("hyprctl"):
                break
        return None

    def system_displays(self):
        monitors = self.monitors()
        if monitors is not None:
            enabled = [m for m in monitors if not m.get("disabled")]
            return {"count": len(enabled), "resolutions": [resolution(m) for m in enabled],
                    "source": "hyprctl"}
        connectors = [
            path for path in entries(self.root / "sys/class/drm", "card*-*")
            if re.fullmatch(r"card[0-9]+-.+", path.name)
        ]
        if connectors:
            connected = [path for path in connectors
                         if read(path / "status", 100) == "connected"]
            resolutions = []
            for path in connected:
                lines = read(path / "modes", 4096).splitlines()
                mode = re.match(r"([0-9]+x[0-9]+)", lines[0]) if lines else None
                resolutions.append(mode.group(1) if mode else None)
            return {"count": len(connected), "resolutions": resolutions, "source": "drm"}
        return {"count": None, "resolutions": [], "source": None}

    def locale(self):
        for key in ("LC_ALL", "LANG"):
            if os.environ.get(key):
                return os.environ[key]
        values = {}
        for line in read(self.system_file("/etc/locale.conf")).splitlines():
            key, sep, value = line.partition("=")
            if sep:
                values[key.strip()] = value.strip().strip(mcp_redact.QUOTES)
        return values.get("LC_ALL") or values.get("LANG") or None

    def components(self):
        hypr = self.core / "desktops/shared/hypr"
        candidates = {
            "toolbox": self.core / "bin/demiarch",
            "floating-desktop": self.core / "desktops/floating",
            "tiling-desktop": self.core / "desktops/tiling",
            "bar": hypr / "demiarch-bar.py",
            "settings": hypr / "settings-window.py",
            "wallpaper": hypr / "wallpaper.sh",
            "local-assistant": hypr / "assistant.py",
            "mcp": self.core / "tools/mcp",
            "offline-docs": self.core / "docs",
            "agent-guide": self.system_file("/usr/share/doc/demiarch/AGENTS.md"),
        }
        result = [name for name, path in candidates.items() if path.exists()]
        plugins = self.xdg("XDG_DATA_HOME", ".local/share") / "demiarch/plugins"
        for line in read(hypr / "plugins.manifest").splitlines():
            fields = line.split()
            if len(fields) < 6 or fields[0].startswith("#") or fields[0] == "hyprland":
                continue
            name = fields[0]
            if re.fullmatch(r"[A-Za-z0-9_-]+", name) and (plugins / (name + ".so")).is_file():
                result.append("plugin:" + name)
        return result

    def system_info(self):
        state = self.state()
        channel = state.get("DEMIARCH_CHANNEL", "").lower()
        if channel == "stable":
            channel = "main"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", channel):
            channel = "main"
        session = os.environ.get("XDG_SESSION_TYPE")
        if not session:
            if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
                session = "wayland"
            elif os.environ.get("DISPLAY"):
                session = "x11"
        kernel = read(self.root / "proc/sys/kernel/osrelease", 4096) or platform.release() or None
        return {
            "demiarch": {
                "version": read(self.core / "VERSION", 4096) or state.get("DEMIARCH_VERSION") or None,
                "channel": channel,
            },
            "kernel": kernel,
            "hyprland": self.hyprland_version(),
            "session_type": session or None,
            "desktop_mode": self.desktop_mode(state),
            "gpus": self.gpus(),
            "displays": self.system_displays(),
            "locale": self.locale(),
            "components": self.components(),
        }

    def displays(self):
        monitors = self.monitors()
        if monitors is None:
            return unavailable("Hyprland display information")
        result = []
        for monitor in monitors:
            rate = number(monitor.get("refreshRate"))
            mirror = monitor.get("mirrorOf")
            result.append({
                "name": monitor.get("name") if isinstance(monitor.get("name"), str) else None,
                "enabled": not bool(monitor.get("disabled")),
                "resolution": resolution(monitor),
                "refresh_rate": round(rate, 2) if rate is not None else None,
                "scale": number(monitor.get("scale")),
                "x": number(monitor.get("x")),
                "y": number(monitor.get("y")),
                "transform": number(monitor.get("transform")),
                "focused": bool(monitor.get("focused")),
                "mirror_of": mirror if isinstance(mirror, str) and mirror not in ("", "none") else None,
            })
        return {"available": True, "displays": result}

    def wallpaper_theme(self):
        state = self.xdg("XDG_STATE_HOME", ".local/state") / "demiarch"

        def first(name):
            lines = read(state / name).splitlines()
            return lines[0] if lines else ""

        mode = "".join(first("wallpaper-mode").split())
        if mode not in {"on", "custom", "off"}:
            mode = "custom"
        scheme = "scheme-fruit-salad"
        scheme_file = state / "color-scheme"
        if scheme_file.is_file() and not scheme_file.is_symlink():
            saved = first("color-scheme").strip().lower().replace("_", "-").replace(" ", "-")
            if not saved.startswith("scheme-"):
                saved = "scheme-" + saved
            if saved in SCHEMES:
                scheme = saved
        current = first("wallpaper-current")
        suffix = Path(current).suffix.lower()
        kind = None
        if current:
            if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
                kind = "image"
            elif suffix in {".mp4", ".mov", ".webm", ".mkv"}:
                kind = "video"
            else:
                kind = "other"
        colors = {}
        for line in read(self.home / ".config/matugen/_base.conf").splitlines():
            match = re.fullmatch(r"\s*(#[0-9A-Fa-f]{6})\s*=\s*([a-z_]+)\s*(?:#.*)?", line)
            if match and match.group(2) in COLOR_NAMES:
                colors[match.group(2)] = match.group(1).lower()
        return {
            "available": True,
            "mode": mode,
            "wallpaper": {"recorded": bool(current), "type": kind},
            "color_scheme": scheme,
            "colors": colors,
            "saved_state": state.is_dir(),
        }

    def sound(self):
        sinks = parse(self.run(["pactl", "-f", "json", "list", "sinks"]))
        if not isinstance(sinks, list):
            return unavailable("Sound information (pactl)")
        sources = parse(self.run(["pactl", "-f", "json", "list", "sources"]))
        info = self.run(["pactl", "info"]) or ""
        defaults = {}
        for line in info.splitlines():
            key, sep, value = line.partition(":")
            if sep and key in {"Default Sink", "Default Source"}:
                defaults[key] = value.strip()

        def summarize(devices, default):
            if not isinstance(devices, list):
                return None
            devices = [d for d in devices if isinstance(d, dict)]
            selected = next((d for d in devices if d.get("name") == default), None) if default else None
            current = None
            if selected is not None:
                volumes = []
                volume = selected.get("volume")
                if isinstance(volume, dict):
                    for channel in volume.values():
                        if isinstance(channel, dict):
                            percent = channel.get("value_percent")
                            if isinstance(percent, str):
                                match = re.fullmatch(r"\s*([0-9]+)\s*%\s*", percent)
                                if match:
                                    volumes.append(int(match.group(1)))
                current = {
                    "volume_percent": round(sum(volumes) / len(volumes)) if volumes else None,
                    "muted": selected.get("mute") if isinstance(selected.get("mute"), bool) else None,
                    "state": selected.get("state") if isinstance(selected.get("state"), str) else None,
                }
            return {"count": len(devices), "default": current}

        return {
            "available": True,
            "outputs": summarize(sinks, defaults.get("Default Sink")),
            "inputs": summarize(sources, defaults.get("Default Source")),
        }

    def network(self):
        general = self.run([
            "nmcli", "-t", "-f", "STATE,CONNECTIVITY,WIFI", "general", "status"])
        if general is None:
            return unavailable("Network information (nmcli)")
        lines = general.strip().splitlines()
        fields = lines[0].split(":") if lines else []
        if len(fields) != 3:
            return unavailable("Network information (nmcli)")
        devices = self.run(["nmcli", "-t", "-f", "TYPE,STATE", "device", "status"])
        listed = None
        if devices is not None:
            listed = []
            for line in devices.splitlines():
                kind, sep, state = line.partition(":")
                if sep:
                    listed.append({"type": kind, "state": state})
        return {
            "available": True,
            "state": fields[0],
            "connectivity": fields[1],
            "wifi": fields[2],
            "devices": listed,
        }

    def call(self, name):
        methods = {
            "get_system_info": self.system_info,
            "get_displays": self.displays,
            "get_wallpaper_theme": self.wallpaper_theme,
            "get_sound": self.sound,
            "get_network": self.network,
        }
        try:
            result = methods[name]()
        except (OSError, ValueError, TypeError, KeyError):
            result = unavailable("The requested information")
        try:
            base = self.root
            return mcp_redact.Redactor(system_root=base, home=self.home)(result)
        except Exception:
            # Never fall back to returning unredacted data.
            return {"available": False, "reason": "Could not remove personal information"}
