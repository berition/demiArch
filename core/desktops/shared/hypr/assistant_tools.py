#!/usr/bin/env python3
"""Fixed, allowlisted tools for the local assistant (#610, part 3).

Read-only status runs directly and is disclosed. Every action waits for a single-use
confirmation from the chat window. Commands are argument lists; nothing uses a shell.
"""
import ipaddress
import json
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import time
import threading
from pathlib import Path

MAX_OUTPUT = 4000
PANELS = {
    "keys": "Keys / Cheatsheet",
    "display-settings": "Displays",
    "hyprland": "Advanced",
    "windows": "Windows",
    "bar": "Bar",
    "notifications": "Notifications",
    "keyboard": "Keyboard",
    "cursor": "Cursor",
    "wallpaper-manager": "Wallpaper Manager",
    "network-manager": "Network Manager",
    "sound": "Sound",
    "apps": "Apps",
    "bluetooth": "Bluetooth",
    "startup": "Startup",
    "screensaver": "Screensaver",
    "update": "Update",
    "ly-settings": "Login Screen",
}
WINDOWS = {
    "sound": ("Sound", "sound.sh"),
    "network": ("Network Manager", "network-manager.sh"),
    "bluetooth": ("Bluetooth", "bluetooth.sh"),
}
# Cosmetic and layout settings only. Displays, input, security and services are excluded.
SETTINGS = {
    "general:border_size": ("int", 0, 20, "Border size"),
    "general:gaps_in": ("gap", 0, 100, "Gaps between windows"),
    "general:gaps_out": ("gap", 0, 100, "Gaps around the screen edges"),
    "decoration:rounding": ("int", 0, 100, "Corner rounding"),
    "decoration:active_opacity": ("opacity", 0.5, 1, "Active window opacity"),
    "decoration:inactive_opacity": ("opacity", 0.5, 1, "Inactive window opacity"),
    "animations:enabled": ("bool", None, None, "Animations"),
    "decoration:blur:enabled": ("bool", None, None, "Background blur"),
    "decoration:shadow:enabled": ("bool", None, None, "Window shadows"),
}
READS = {
    "sound": "sound status",
    "display": "display status",
    "network": "network status",
    "bluetooth": "Bluetooth status",
    "updates": "cached update status",
    "apps": "apps status",
    "disk_memory": "disk and memory usage",
    "failed_units": "failed system and user services",
    "hyprland_config_errors": "Hyprland configuration errors",
}


class Rejected(ValueError):
    pass


def same_value(current, expected):
    if isinstance(current, bool) or isinstance(expected, bool):
        return type(current) is bool and type(expected) is bool and current == expected
    return current == expected


def suggestion(name):
    text = str(name).lower()
    rules = [
        (("display", "monitor", "resolution", "screen"), "Displays (display-settings)"),
        (("update", "upgrade"), "Update (update)"),
        (("install", "remove", "uninstall", "package", "pacman", "app"), "Apps (apps)"),
        (("service", "restart", "systemctl", "startup"), "Startup (startup)"),
        (("sound", "volume", "audio"), "Sound (sound)"),
        (("network", "wifi", "internet"), "Network Manager (network-manager)"),
        (("bluetooth",), "Bluetooth (bluetooth)"),
    ]
    for words, panel in rules:
        if any(word in text for word in words):
            return panel
    return "Advanced (hyprland) or the Settings Hub (Super+Ctrl+Space)"


MAC = re.compile(
    r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}([:_-]))(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HOME_PATH = re.compile(r"/(?:home|Users)/[^/\s\"'<>:,;)\]]+")
ROOT_PATH = re.compile(r"(?<![\w/])/root(?=/|[\s\"']|$)")
IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?![\w.])")
IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?:/\d{1,3})?(?![\w:])")
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")

PRIVATE_KEYS = {
    "ssid", "essid", "bssid", "mac", "macaddress", "hwaddr", "address", "uuid",
    "serial", "connection", "activeconnection", "hostname", "username", "user",
    "email", "password", "psk", "secret", "token", "alias",
}


def _private_key(key, kind):
    normal = re.sub(r"[^a-z0-9]", "", str(key).lower())
    if normal in PRIVATE_KEYS or normal.endswith("ssid"):
        return True
    if kind == "network" and normal in {"name", "displayname", "profilename"}:
        return True
    if kind == "bluetooth" and normal in {"name", "displayname"}:
        return True
    return False


def collect_hardware_serials(payload):
    """Collect hardware serials from JSON data or text, including make|model|serial tokens."""
    found = set()

    def add(value):
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (int, float)):
            value = str(value)
        if isinstance(value, str):
            value = value.strip()
            if value and value not in {"--", "[redacted]"}:
                found.add(value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)
        elif isinstance(value, dict):
            walk(value)

    def token(value):
        if isinstance(value, str):
            parts = value.split("|", 2)
            if len(parts) == 3:
                add(parts[2])
        elif isinstance(value, (list, tuple)):
            for item in value:
                token(item)
        elif isinstance(value, dict):
            for item in value.values():
                token(item)

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                normal = re.sub(r"[^a-z0-9]", "", str(key).lower())
                if "serial" in normal:
                    add(item)
                elif normal == "hardwareset":
                    token(item)
                else:
                    walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            stripped = value.strip()
            if stripped[:1] in ("{", "["):
                try:
                    nested = json.loads(stripped)
                except ValueError:
                    nested = None
                if isinstance(nested, (dict, list)):
                    walk(nested)

    if isinstance(payload, str):
        try:
            parsed = json.loads(payload)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            walk(parsed)
        else:
            for match in re.finditer(
                    r"""(?i)\b[\w-]*serial[\w-]*["']?\s*[:=]\s*(?:"([^"\n]+)"|'([^'\n]+)'|([^\s,;}\]]+))""",
                    payload):
                for group in match.groups():
                    if group:
                        add(group)
            for match in HARDWARE_SET.finditer(payload):
                body = match.group(2)
                try:
                    token(json.loads(body))
                except ValueError:
                    for item in re.split(r'[\[\]",]', body):
                        token(item.strip())
    else:
        walk(payload)
    return found


HARDWARE_SET = re.compile(r'(?i)(hardware_set["\']?\s*[:=]\s*)(\[[^\]]*\]|"[^"\n]*"|[^\n]+)')


def redact_hardware_serials(text, known=()):
    """Replace every known hardware serial wherever it occurs, including as a substring."""
    text = str(text)
    serials = collect_hardware_serials(text)
    serials.update(str(value).strip() for value in known if value is not None and str(value).strip())
    serials.discard("[redacted]")

    def scrub_item(item):
        if isinstance(item, str):
            parts = item.split("|", 2)
            if len(parts) == 3 and parts[2].strip():
                return parts[0] + "|" + parts[1] + "|[redacted]"
            return item
        if isinstance(item, list):
            return [scrub_item(v) for v in item]
        if isinstance(item, dict):
            return {k: scrub_item(v) for k, v in item.items()}
        return item

    def scrub_hardware(match):
        body = match.group(2)
        try:
            parsed = json.loads(body)
        except ValueError:
            def scrub_text(m):
                return scrub_item(m.group(0))
            body = re.sub(r'[^\[\]",\n|]*\|[^\[\]",\n|]*\|[^\[\]",\n]+', scrub_text, body)
            return match.group(1) + body
        return match.group(1) + json.dumps(scrub_item(parsed), ensure_ascii=False, separators=(",", ":"))

    text = HARDWARE_SET.sub(scrub_hardware, text)
    if serials:
        variants = set(serials)
        variants.update(json.dumps(v, ensure_ascii=False)[1:-1] for v in serials)
        variants.discard("")
        pattern = "|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True))
        pieces = re.split(r"(\[redacted\]|\[REDACTED-[A-Z-]+\])", text)
        text = "".join(piece if i % 2 else re.sub(pattern, "[redacted]", piece)
                       for i, piece in enumerate(pieces))
    return text


def redact(text, kind=""):
    """Remove obvious personal data before output reaches the model or the chat history."""
    text = ANSI.sub("", str(text))
    text = redact_hardware_serials(text, collect_hardware_serials(text))
    found = set()

    def collect(value, parent=""):
        if isinstance(value, dict):
            return {k: (hide(v) if _private_key(k, kind) else collect(v, k))
                    for k, v in value.items()}
        if isinstance(value, list):
            return [collect(v, parent) for v in value]
        return value

    def hide(value):
        if isinstance(value, str):
            if value and value not in {"--", "<Hidden network>"}:
                found.add(value)
                return "[redacted]"
            return value
        if isinstance(value, list):
            return [hide(v) for v in value]
        if isinstance(value, dict):
            return collect(value)
        return value

    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, (dict, list)):
        text = json.dumps(collect(data), ensure_ascii=False, separators=(",", ":"))

    for match in re.finditer(
            r"""(?im)\b(?:e?ssid|bssid|connection|ssid)\b\s*[:=]\s*["']?([^"'\n,;}]+)""", text):
        value = match.group(1).strip()
        if value and value != "[redacted]":
            found.add(value)

    for value in sorted(found, key=len, reverse=True):
        text = text.replace(value, "[redacted]")

    home = str(Path.home())
    if home and home != "/":
        text = re.sub(re.escape(home) + r"(?=/|[\s\"',;:)\]}]|$)", "~", text)
    text = HOME_PATH.sub("~", text)
    text = ROOT_PATH.sub("~", text)
    text = MAC.sub("[MAC]", text)
    text = EMAIL.sub("[email]", text)

    def ipv4(match):
        raw = match.group(0)
        try:
            ipaddress.ip_address(raw.split("/")[0])
        except ValueError:
            return raw
        return "[IP]"

    def ipv6(match):
        raw = match.group(0)
        try:
            ipaddress.IPv6Address(raw.split("/")[0])
        except ValueError:
            return raw
        return "[IP]"

    text = IPV4.sub(ipv4, text)
    text = IPV6.sub(ipv6, text)
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32 and ord(ch) != 127)


def limited(text):
    text = text.strip()
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + "\n(Output truncated.)"
    return text or "(No output.)"


def _spec(name, description, properties=None, required=()):
    properties = properties or {}
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": list(required), "additionalProperties": False}}}


def schemas_static():
    return [
        _spec("search_docs", "Search local demiArch documentation.",
              {"query": {"type": "string", "description": "What to search for"}}, ["query"]),
        _spec("read_status", "Read current status without changing anything.",
              {"kind": {"type": "string", "enum": list(READS)}}, ["kind"]),
        _spec("open_panel", "Propose opening a registered settings panel. Requires user confirmation.",
              {"id": {"type": "string", "enum": list(PANELS)}}, ["id"]),
        _spec("open_window", "Propose opening Sound, Network or Bluetooth as a normal window. "
              "Requires user confirmation.",
              {"window": {"type": "string", "enum": list(WINDOWS)}}, ["window"]),
        _spec("open_updater", "Propose opening the Updater window without installing updates. "
              "Requires user confirmation."),
        _spec("propose_setting",
              "Propose changing one demiArch setting. Nothing is written until the user confirms. "
              "Use a settings key from search_settings or get_setting.",
              {"key": {"type": "string"},
               "value": {"description": "The proposed value."}}, ["key", "value"]),
        _spec("undo_last_change",
              "Undo the most recent setting change in this chat session, using its existing card. "
              "Use this when the user asks to put it back or undo the last change."),
        _spec("set_reduced_effects", "Propose turning reduced effects on or off. Requires user confirmation.",
              {"state": {"type": "string", "enum": ["on", "off"]}}, ["state"]),
        _spec("set_mode", "Propose switching the desktop between floating and tiling. Requires user confirmation.",
              {"mode": {"type": "string", "enum": ["floating", "tiling"]}}, ["mode"]),
        _spec("set_volume", "Propose setting the default output volume, 0 to 100 percent. "
              "Requires user confirmation.",
              {"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ["percent"]),
    ]


ARGS = {
    "search_docs": {"query"},
    "read_status": {"kind"},
    "open_panel": {"id"},
    "open_window": {"window"},
    "open_updater": set(),
    "propose_setting": {"key", "value"},
    "undo_last_change": set(),
    "set_reduced_effects": {"state"},
    "set_mode": {"mode"},
    "set_volume": {"percent"},
}
READ_ONLY = {"search_docs", "read_status"}


def choice(value, allowed, label):
    if not isinstance(value, str) or value not in allowed:
        raise Rejected(f"Invalid {label}.")
    return value


def setting_value(key, value, restoring=False):
    choice(key, SETTINGS, "setting")
    kind, low, high, _label = SETTINGS[key]
    if isinstance(value, bool):
        raw = "true" if value else "false"
    elif isinstance(value, int):
        raw = str(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise Rejected("Invalid setting value.")
        raw = f"{value:g}"
    elif isinstance(value, str):
        raw = value.strip()
    else:
        raise Rejected("Invalid setting value.")
    if len(raw) > 40:
        raise Rejected("Invalid setting value.")
    if kind == "bool":
        if raw not in ("true", "false"):
            raise Rejected(f"{key} must be true or false.")
        return raw
    if kind == "opacity":
        if not re.fullmatch(r"(?:0(?:\.\d{1,3})?|1(?:\.0{1,3})?|\.\d{1,3})", raw):
            raise Rejected(f"{key} must be a number from {low} to {high}.")
        number = float(raw)
        if not (0 if restoring else low) <= number <= high:
            raise Rejected(f"{key} must be a number from {low} to {high}.")
        return f"{number:g}"
    if kind == "gap" or kind == "int":
        parts = raw.split(" ")
        if not parts or (kind == "int" and len(parts) != 1) or len(parts) > 4:
            raise Rejected(f"{key} must be a whole number.")
        pattern = r"-?\d{1,4}" if restoring else r"\d{1,4}"
        for part in parts:
            if not re.fullmatch(pattern, part):
                raise Rejected(f"{key} must be a whole number from {low} to {high}.")
            if not restoring and not low <= int(part) <= high:
                raise Rejected(f"{key} must be a whole number from {low} to {high}.")
        return " ".join(str(int(p)) for p in parts)
    raise Rejected("Invalid setting.")


def display_value(value):
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


FRIENDLY_SETTINGS = {
    "general:border_size": "Border size",
    "decoration:rounding": "Window rounding",
    "general:gaps_in": "Inner gaps",
    "general:gaps_out": "Outer gaps",
    "decoration:active_opacity": "Active window opacity",
    "decoration:inactive_opacity": "Inactive window opacity",
    "animations:enabled": "Animations",
    "decoration:blur:enabled": "Blur",
    "decoration:shadow:enabled": "Shadows",
}


def friendly_change(proposal, value):
    keys = (proposal.setting_key, proposal.args.get("key"))
    label_from_server = getattr(proposal, "label", "")
    if (any(k in ("general:border_size", "general.border_size") for k in keys)
            or label_from_server.lower() == "border size") and value == 0:
        return "Borders removed"
    label = FRIENDLY_SETTINGS.get(proposal.setting_key) or getattr(proposal, "label", "")
    if not label:
        key = proposal.setting_key
        label = re.split(r"[:/]", key)[-1].replace("_", " ").strip().capitalize() or "Setting"
    label = label[0].upper() + label[1:].lower() if label.istitle() else label
    if isinstance(value, bool):
        return label + " turned " + ("on" if value else "off")
    return label + " set to " + display_value(value)


class Proposal:
    def __init__(self, name, args, description, argv, launch=False, old=None, undo=False):
        self.token = secrets.token_urlsafe(18)
        self.name = name
        self.args = dict(args)
        self.description = description
        self.argv = list(argv)
        self.launch = launch
        self.old = old
        self.undo = undo
        self.state = "pending"
        self.undo_action = None
        self.ui_order = 0


class Tools:
    def __init__(self, core, search_docs=None, cancelled=RuntimeError):
        self.core = Path(core)
        self.hypr = self.core / "desktops" / "shared" / "hypr"
        self.search_docs = search_docs
        self.cancelled = cancelled
        self.lock = threading.RLock()
        self.proposals = {}
        self.closed = False
        self.mcp = None
        self.undo_sequence = 0

    def script(self, name, *args):
        return ["bash", str(self.hypr / name), *args]

    def cli(self, *args):
        return ["bash", str(self.core / "bin" / "demiarch"), *args]

    def check(self, op=None):
        if self.closed:
            raise self.cancelled()
        if op is not None:
            op.check()

    def run(self, argv, op=None, timeout=10, env_extra=None):
        """Run one argument list with a bounded wait and return (exit code, output)."""
        self.check(op)
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise Rejected("Invalid command.")
        if os.geteuid() == 0:
            raise Rejected("The assistant does not run commands as root.")
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if env_extra:
            env.update(env_extra)
        with tempfile.TemporaryFile() as out:
            try:
                proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT, shell=False, env=env,
                                        start_new_session=True)
            except OSError as exc:
                return 127, str(exc)
            deadline = time.monotonic() + timeout
            try:
                while True:
                    try:
                        code = proc.wait(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= deadline:
                            raise subprocess.TimeoutExpired(argv, timeout)
                        if op is not None and op.event.is_set():
                            raise self.cancelled()
            except BaseException as exc:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=2)
                if isinstance(exc, subprocess.TimeoutExpired):
                    return 124, "The command timed out."
                raise
            out.seek(0)
            data = out.read(256 * 1024)
        return code, data.decode("utf-8", errors="replace")

    def launch(self, argv):
        self.check()
        if os.geteuid() == 0:
            raise Rejected("The assistant does not run commands as root.")
        env = os.environ.copy()
        env.pop("DEMIARCH_ROFI_ANCHOR", None)
        env.pop("DEMIARCH_UPDATER_TERMINAL", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, shell=False, env=env,
                                start_new_session=True)
        try:
            code = proc.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            threading.Thread(target=proc.wait, daemon=True).start()
            return
        if code != 0:
            raise RuntimeError(f"The window could not be opened (exit {code}).")

    def panels(self):
        result = {}
        registry = self.core / "desktops" / "shared" / "settings-apps"
        for ident, label in PANELS.items():
            path = registry / f"demiarch-{ident}.desktop"
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lines = set(text.splitlines())
            if "Type=Application" in lines and "Hidden=true" not in lines and any(
                    line.startswith("X-demiArch-Action=") and line.split("=", 1)[1].strip()
                    for line in lines):
                result[ident] = label
        return result

    def schemas(self):
        schemas = list(schemas_static())
        if self.mcp is not None:
            schemas.extend(self.mcp.schemas())
        return schemas

    def handle(self, call, op=None):
        """Return ('read', label, output), ('proposal', Proposal, '') or raise Rejected."""
        self.check(op)
        if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
            raise Rejected("Invalid tool call.")
        fn = call["function"]
        name = fn.get("name")
        if isinstance(name, str) and name in ("list_categories", "list_settings", "search_settings", "get_setting"):
            return self.read_mcp(name, fn.get("arguments", {}), op)
        if not isinstance(name, str) or name not in ARGS:
            raise Rejected(
                "That tool is not available. The assistant does not change displays, restart services, "
                f"run updates, install or remove packages, or do anything as root. Suggest opening "
                f"{suggestion(name)}, or use a settings panel.")
        args = fn.get("arguments", {})
        if args is None and not ARGS[name]:
            args = {}
        if not isinstance(args, dict):
            raise Rejected("Tool arguments must be an object.")
        if set(args) != ARGS[name]:
            raise Rejected(f"Invalid arguments for {name}.")
        if name == "undo_last_change":
            with self.lock:
                available = [p for p in self.proposals.values() if p.undo and p.state == "pending"]
                latest = max(available, key=lambda p: p.ui_order, default=None)
            return "undo", latest, ""
        if name in READ_ONLY:
            return self.read(name, args, op)
        proposal = self.prepare(name, args, op)
        with self.lock:
            self.check(op)
            self.proposals[proposal.token] = proposal
        return "proposal", proposal, ""

    def read_mcp(self, name, args, op=None):
        self.check(op)
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise Rejected("Tool arguments must be an object.")
        if self.mcp is None:
            return "read", "settings", "Settings tools are unavailable."
        try:
            text = self.mcp.call(name, args)
        except Exception:
            self.mcp.used_unavailable = True
            return "read", "settings", "Settings tools are unavailable."
        return "read", "settings", limited(redact(text))

    def read(self, name, args, op=None):
        if name == "search_docs":
            query = args["query"]
            if not isinstance(query, str) or not query.strip() or len(query) > 300 \
                    or any(ord(ch) < 32 for ch in query):
                raise Rejected("Invalid documentation search.")
            chunks = self.search_docs(query) if self.search_docs else []
            text = "\n\n".join(f"[{c['source']} — {c['title']}]\n{c['text']}" for c in chunks)
            sources = list(dict.fromkeys(c["source"] for c in chunks))
            label = "documentation" + (f" ({', '.join(sources)})" if sources else " (no matching sources)")
            return "read", redact(label), limited(redact(text))
        kind = choice(args["kind"], READS, "status type")
        label = READS[kind]
        if kind == "disk_memory":
            lines = []
            try:
                usage = shutil.disk_usage("/")
                gib = 1024 ** 3
                lines.append(f"Disk /: {usage.used / gib:.1f} GiB used of {usage.total / gib:.1f} GiB, "
                             f"{usage.free / gib:.1f} GiB free")
            except OSError:
                lines.append("Disk usage is unavailable.")
            try:
                mem = Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace")
                for line in mem.splitlines():
                    if line.split(":", 1)[0] in {"MemTotal", "MemAvailable", "MemFree", "SwapTotal", "SwapFree"}:
                        lines.append(line)
            except OSError:
                lines.append("Memory usage is unavailable.")
            self.check(op)
            return "read", label, limited(redact("\n".join(lines)))

        extra = None
        if kind == "failed_units":
            commands = [
                ("System", ["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"]),
                ("User", ["systemctl", "--user", "--failed", "--no-legend", "--plain", "--no-pager"]),
            ]
            parts = []
            for title, argv in commands:
                code, out = self.run(argv, op)
                safe = redact(out, kind).strip()
                if code:
                    parts.append(f"{title}: could not read ({safe or code})")
                else:
                    parts.append(f"{title}: {safe or 'no failed units'}")
            return "read", label, limited("\n".join(parts))

        updates = self.core / "desktops" / "shared" / "waybar" / "updates.sh"
        commands = {
            "sound": self.script("sound.sh", "status"),
            "display": self.script("display.sh", "status", "--json"),
            "network": self.script("network-manager.sh", "--dump"),
            "bluetooth": ["python3", "-B", str(self.hypr / "bluetooth.py"), "--dump"],
            "updates": ["bash", str(updates), "show"],
            "apps": self.cli("apps", "status", "--json"),
            "hyprland_config_errors": ["hyprctl", "configerrors"],
        }
        if kind == "updates":
            extra = {"DEMIARCH_UPDATES_CACHE_ONLY": "1"}
        code, out = self.run(commands[kind], op, env_extra=extra)
        # Redact before cutting, so a truncated value cannot slip through.
        safe = redact(out, kind)
        if code:
            safe = f"Could not read {label} (exit {code}).\n{safe}"
        return "read", label, limited(safe)

    def volume(self, op=None):
        code, out = self.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], op)
        match = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", out)
        if code or not match:
            return None
        return round(float(match.group(1)) * 100)

    def mcp_json(self, method, *args):
        if self.mcp is None:
            raise Rejected("Settings tools are unavailable.")
        try:
            return getattr(self.mcp, method)(*args)
        except Exception as exc:
            self.mcp.used_unavailable = True
            raise Rejected("Settings tools are unavailable.") from exc

    def propose_setting(self, args, op=None):
        self.check(op)
        key = args.get("key")
        if not isinstance(key, str) or not key.strip() or len(key) > 200:
            raise Rejected("Invalid setting.")
        value = args.get("value")
        if isinstance(value, str) and any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise Rejected("value must not contain control characters (below U+0020 or U+007F)")
        preview = self.mcp_json("preview_setting", key, value)
        if "error" in preview:
            raise Rejected(str(preview["error"]))
        old = preview.get("old_value")
        new = preview.get("new_value")
        proposal = Proposal(
            "propose_setting", {"key": key, "value": value},
            "Change " + key + "?" + chr(10) + "Current value: " + json.dumps(old, ensure_ascii=False)
            + chr(10) + "New value: " + json.dumps(new, ensure_ascii=False),
            [], old=old)
        proposal.applied = new
        proposal.undo_call = preview.get("undo")
        proposal.setting_key = preview.get("key") or key
        proposal.label = str(preview.get("label") or "")
        return proposal

    def prepare(self, name, args, op=None):
        if name == "propose_setting":
            return self.propose_setting(args, op)
        if name == "open_panel":
            ident = choice(args["id"], PANELS, "panel")
            panels = self.panels()
            if ident not in panels:
                raise Rejected("That panel is not registered.")
            if ident == "update":
                self.require_display()
            return Proposal(name, args, f"Open the {panels[ident]} settings panel?",
                            self.settings_launch(ident), launch=True)
        if name == "open_window":
            window = choice(args["window"], WINDOWS, "window")
            label, script = WINDOWS[window]
            return Proposal(name, args, f"Open {label} as a normal window?",
                            self.script(script), launch=True)
        if name == "open_updater":
            self.require_display()
            # Only the graphical updater: updater.sh otherwise falls back to running an update.
            return Proposal(name, args, "Open the Updater? Opening it does not install updates.",
                            ["python3", "-B", str(self.hypr / "demiarch-updater.py")], launch=True)
        if name == "set_reduced_effects":
            state = choice(args["state"], ("on", "off"), "reduced effects state")
            return Proposal(name, args, f"Turn reduced effects {state}?",
                            self.cli("reduced-effects", state))
        if name == "set_mode":
            mode = choice(args["mode"], ("floating", "tiling"), "desktop mode")
            return Proposal(name, args, f"Switch the desktop to {mode} mode?",
                            self.cli("mode", mode))
        if name == "set_volume":
            value = args["percent"]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise Rejected("Volume must be a number.")
            if not math.isfinite(value) or value < 0:
                raise Rejected("Volume must be between 0 and 100.")
            capped = min(100, value)
            percent = int(round(capped))
            old = self.volume(op)
            previous = f"Current value: {old}%\n" if old is not None else ""
            note = "\nVolume is capped at 100%." if value > 100 else ""
            return Proposal(name, {"percent": percent},
                            f"Change the output volume?\n{previous}New value: {percent}%{note}",
                            ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{percent}%"])
        raise Rejected("Unknown action.")

    def settings_launch(self, ident):
        # The installed ~/.config/hypr link lets the cheatsheet find the current mode's file.
        installed = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hypr" / "settings.sh"
        own = self.hypr / "settings.sh"
        try:
            if installed.is_file() and installed.resolve() == own.resolve():
                return ["bash", str(installed), "launch", ident]
        except OSError:
            pass
        return ["bash", str(own), "launch", ident]

    @staticmethod
    def require_display():
        if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
            raise Rejected("The Updater can only be opened from a graphical desktop.")

    def _take(self, proposal):
        with self.lock:
            if not isinstance(proposal, Proposal) or self.proposals.get(proposal.token) is not proposal:
                raise Rejected("This proposal is no longer valid.")
            del self.proposals[proposal.token]
            if self.closed or proposal.state != "pending":
                raise Rejected("This proposal is no longer valid.")
            proposal.state = "running"

    def cancel(self, proposal):
        with self.lock:
            if isinstance(proposal, Proposal) and self.proposals.get(proposal.token) is proposal:
                del self.proposals[proposal.token]
                proposal.state = "cancelled"
                return True
        return False

    def invalidate(self, include_undo=True):
        with self.lock:
            for token, proposal in list(self.proposals.items()):
                if include_undo or not proposal.undo:
                    proposal.state = "cancelled"
                    del self.proposals[token]

    def close(self):
        with self.lock:
            self.closed = True
            self.invalidate()
            if self.mcp is not None:
                self.mcp.close()

    def confirm(self, proposal, op=None):
        """Consume a proposal and run it once. Return (message, undo proposal or None)."""
        self._take(proposal)
        try:
            self.check(op)
            gated_enabled = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") \
                / "demiarch" / "local-assistant"
            if not gated_enabled.is_file():
                raise Rejected("The local assistant is turned off.")
            if proposal.name in ("propose_setting", "undo_setting"):
                key = proposal.setting_key
                before = self.mcp_json("read_setting", key)
                if "error" in before or "value" not in before:
                    raise Rejected("Could not read the current setting. Nothing was changed.")
                current = before["value"]
                expected = proposal.old if proposal.name == "propose_setting" else proposal.applied
                if not same_value(current, expected):
                    raise Rejected("This setting was changed elsewhere, from "
                                   + json.dumps(expected, ensure_ascii=False)
                                   + " to " + json.dumps(current, ensure_ascii=False)
                                   + (". It was not restored." if proposal.undo
                                      else ". Nothing was changed; ask again to review the new value."))
            self.check(op)
            if proposal.name == "open_updater" or (
                    proposal.name == "open_panel" and proposal.args.get("id") == "update"):
                self.require_display()
            if proposal.name == "open_panel" and proposal.args["id"] not in self.panels():
                raise Rejected("That panel is no longer registered.")
            if proposal.name in ("propose_setting", "undo_setting"):
                key = proposal.setting_key
                value = proposal.args["value"] if proposal.name == "propose_setting" else proposal.old
                try:
                    result = self.mcp_json("apply_setting", key, value, expected)
                except Rejected as exc:
                    raise Rejected("Could not apply the change: " + str(exc)) from exc
                if "error" in result:
                    raise Rejected("Could not apply the change: " + str(result["error"]))
                wanted = proposal.applied if proposal.name == "propose_setting" else proposal.old
                verification_error = None
                actual = wanted
                try:
                    checked = self.mcp_json("read_setting", key)
                except Rejected:
                    verification_error = ("The change was sent, but it could not be verified because "
                                          "the setting could not be read back.")
                else:
                    if "error" in checked or "value" not in checked:
                        verification_error = ("The change was sent, but the setting could not be read back "
                                              "to verify it.")
                    else:
                        actual = checked["value"]
                        if not same_value(actual, wanted):
                            verification_error = ("Could not verify the change: expected "
                                                  + json.dumps(wanted, ensure_ascii=False)
                                                  + ", but the setting is "
                                                  + json.dumps(actual, ensure_ascii=False) + ".")
                if verification_error and proposal.name == "undo_setting":
                    raise Rejected(verification_error)
                undo = None
                if proposal.name == "undo_setting":
                    message = "Restored"
                else:
                    message = ("Error: " + verification_error if verification_error
                               else friendly_change(proposal, actual))
                    undo = Proposal(
                        "undo_setting", {"key": key, "value": proposal.old},
                        "Restore " + display_value(proposal.old) + "?",
                        [], old=proposal.old, undo=True)
                    undo.setting_key = key
                    # Keep the confirmed change-elsewhere check even when verification failed.
                    undo.applied = wanted if verification_error else actual
                    undo.undo_call = result.get("undo")
                    with self.lock:
                        self.undo_sequence += 1
                        undo.ui_order = self.undo_sequence
            elif proposal.launch:
                self.launch(proposal.argv)
                message = proposal.description.split("?")[0].replace("Open ", "Opened ", 1) + "."
                undo = None
            else:
                # A confirmed mutation finishes or times out; don't leave it half applied.
                code, out = self.run(proposal.argv, None, timeout=30)
                if code:
                    raise RuntimeError(f"The action failed (exit {code}). {limited(redact(out))}")
                undo = None
                if proposal.name == "set_volume":
                    message = f"Volume set to {proposal.args['percent']}%."
                elif proposal.name == "set_mode":
                    message = f"Switched to {proposal.args['mode']} mode."
                elif proposal.name == "set_reduced_effects":
                    message = f"Reduced effects turned {proposal.args['state']}."
                else:
                    message = "Done."
            with self.lock:
                proposal.state = "done"
                if undo is not None:
                    if self.closed:
                        undo = None
                    else:
                        self.proposals[undo.token] = undo
            return message, undo
        except BaseException:
            proposal.state = "failed"
            raise
