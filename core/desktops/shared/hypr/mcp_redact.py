"""Shared redaction for system information, diagnostics and bug reports.

Redactor() discovers the current computer's identifiers. Pass it text or nested
JSON-like data to get the same structure with private values removed.
"""
import getpass
import ipaddress
import os
import pwd
import re
import socket
import stat
from pathlib import Path

ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
MARK = re.compile(r"(\[REDACTED-[A-Z]+(?:-[A-Z]+)*\]|\[redacted\])")
PLACEHOLDERS = {
    "", "none", "unknown", "default string", "not specified", "not applicable",
    "to be filled by o.e.m.", "n/a", "--", "0", "true", "false", "null",
}

LABELS = [
    ("SERIAL", r"(?:[\w-]*serial(?:[ _-]?(?:number|num|no))?|s/n|wwn|wwid)"),
    ("ID", r"(?:[\w-]*uuid|[\w-]*machine[-_ ]?id|boot[-_ ]?id|hardware[-_ ]?id)"),
    ("HOST", r"(?:host[-_ ]?name|computer[-_ ]?name)"),
    ("USER", r"(?:user[-_ ]?name|user|login)"),
    ("MAC", r"(?:mac(?:[ _-]?address)?|hwaddr|bssid)"),
    ("NETWORK", r"(?:e?ssid)"),
]
LABELED_VALUE = r"""(\[REDACTED-[A-Z]+(?:-[A-Z]+)*\]|"[^"\n]*"|'[^'\n]*'|[^\s,;&}\]"'<]+)"""
LABELED = [
    (kind, re.compile(
        r"(?<![\w-])(" + label + r"""["']?\s*[:=]\s*)""" + LABELED_VALUE, re.I))
    for kind, label in LABELS
]

MAC = re.compile(
    r"(?i)(?<![0-9a-f])[0-9a-f]{2}([:_-])(?:[0-9a-f]{2}\1){4}[0-9a-f]{2}(?![0-9a-f])")
CISCO_MAC = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}(?![0-9a-f])")
UUID = re.compile(
    r"(?i)(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])")
LONG_HEX = re.compile(r"(?i)(?<![0-9a-f])(?:0x)?(?:[0-9a-f]{64}|[0-9a-f]{32})(?![0-9a-f])")
IPV4 = re.compile(r"(?<![0-9])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?:/[0-9]{1,2})?(?![0-9])")
IPV6_CANDIDATE = re.compile(
    r"(?<![0-9A-Za-z_:])[0-9A-Fa-f:.]*:[0-9A-Fa-f:.]*(?:%[A-Za-z0-9_-]+)?(?:/[0-9]{1,3})?")
HOME = re.compile(r"""(?<![A-Za-z0-9_.-])/(?:home|Users)/[^/\s"'<>:,;()\[\]{}]+""")
BACKSLASH = chr(92)
QUOTES = chr(34) + chr(39)


def read_text(path, limit=131072):
    """Read a small regular text file; return an empty string when it is unavailable."""
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return ""
        with os.fdopen(fd, "rb") as stream:
            fd = None
            return stream.read(limit).decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return ""
    finally:
        if fd is not None:
            os.close(fd)


def outside_marks(text, fn):
    return "".join(piece if i % 2 else fn(piece)
                   for i, piece in enumerate(MARK.split(text)))


def field_kind(key):
    normal = re.sub(r"[^a-z0-9]", "", str(key).lower())
    if "serial" in normal or normal in {"sn", "wwn", "wwid", "eui", "nguid"}:
        return "SERIAL"
    if "uuid" in normal or normal in {"machineid", "bootid", "guid", "hardwareid",
                                      "hardwaresetid"}:
        return "ID"
    if normal in {"hostname", "statichostname", "prettyhostname", "transienthostname",
                  "computername", "host"}:
        return "HOST"
    if normal in {"username", "user", "login", "loginname"}:
        return "USER"
    if normal in {"mac", "macaddress", "hwaddr", "bssid"}:
        return "MAC"
    if normal in {"ip", "ipaddress", "ipv4", "ipv6", "ip4", "ip6"}:
        return "IP"
    if normal in {"ssid", "essid"}:
        return "NETWORK"
    return None


class Redactor:
    def __init__(self, system_root="/", home=None, discover=True):
        self.root = Path(system_root)
        self.known = {}
        self.homes = set()
        if home is not None:
            self.add_home(home)
        if discover:
            self.discover(home)

    def file(self, name):
        return read_text(self.root / name.lstrip("/"), 4096).strip()

    def add(self, value, kind):
        if value is None or isinstance(value, bool):
            return
        value = str(value).strip()
        if value.lower() in PLACEHOLDERS or MARK.fullmatch(value):
            return
        self.known.setdefault(value, kind)

    def add_home(self, home):
        home = str(home or "").rstrip("/")
        if home:
            self.homes.add(home)

    def discover(self, home=None):
        users = set()
        try:
            entry = pwd.getpwuid(os.getuid())
            users.add(entry.pw_name)
            self.add_home(entry.pw_dir)
            full = entry.pw_gecos.split(",")[0].strip()
            if " " in full:
                self.add(full, "USER")
        except (KeyError, OSError):
            pass
        try:
            users.add(getpass.getuser())
        except (KeyError, OSError, ImportError):
            pass
        for key in ("USER", "LOGNAME", "SUDO_USER", "DEMIARCH_USER"):
            if os.environ.get(key):
                users.add(os.environ[key])
        current_home = home if home is not None else os.environ.get("HOME")
        if current_home:
            self.add_home(current_home)
            self.add_home(os.path.realpath(current_home))

        state_file = os.environ.get("DEMIARCH_STATE_FILE")
        base = os.environ.get("DEMIARCH_DESTDIR")
        if state_file:
            state = read_text(state_file)
        elif base:
            state = read_text(base + "/etc/demiarch/state.conf")
        else:
            state = self.file("/etc/demiarch/state.conf")
        for line in state.splitlines():
            if line.startswith("DEMIARCH_USER="):
                users.add(line.split("=", 1)[1].strip().strip(QUOTES))

        for user in users:
            if user and user != "root":
                self.add(user, "USER")

        hosts = {socket.gethostname(), self.file("/etc/hostname"),
                 self.file("/proc/sys/kernel/hostname"), os.environ.get("HOSTNAME", "")}
        for line in self.file("/etc/machine-info").splitlines():
            if line.startswith("PRETTY_HOSTNAME="):
                hosts.add(line.split("=", 1)[1].strip().strip(QUOTES))
        for host in hosts:
            host = host.strip()
            if host:
                self.add(host, "HOST")
                self.add(host.split(".")[0], "HOST")

        for name in ("/etc/machine-id", "/var/lib/dbus/machine-id",
                     "/proc/sys/kernel/random/boot_id", "/sys/class/dmi/id/product_uuid"):
            self.add(self.file(name), "ID")
        for name in ("product_serial", "board_serial", "chassis_serial"):
            self.add(self.file("/sys/class/dmi/id/" + name), "SERIAL")
        patterns = (
            ("sys/block/*/device/serial", "SERIAL"),
            ("sys/block/*/serial", "SERIAL"),
            ("sys/block/*/wwid", "SERIAL"),
            ("sys/class/nvme/*/serial", "SERIAL"),
            ("sys/bus/usb/devices/*/serial", "SERIAL"),
            ("sys/class/net/*/address", "MAC"),
            ("sys/class/net/*/perm_address", "MAC"),
        )
        for pattern, kind in patterns:
            for path in self.root.glob(pattern):
                value = read_text(path, 4096).strip()
                if value and value != "00:00:00:00:00:00":
                    self.add(value, kind)
                    if kind == "MAC":
                        self.add(value.replace(":", "_"), "MAC")
                        self.add(value.replace(":", "-"), "MAC")

    def learn(self, value):
        """Remember identifiers carried in labeled fields of a structured result."""
        if isinstance(value, dict):
            for key, item in value.items():
                kind = field_kind(key)
                if kind and isinstance(item, (str, int)) and not isinstance(item, bool):
                    self.add(item, kind)
                else:
                    self.learn(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self.learn(item)

    def known_values(self, text):
        if not self.known:
            return text
        lookup = {}
        broad, bounded = [], []
        for value, kind in self.known.items():
            lookup[value.lower()] = kind
            if kind in {"SERIAL", "ID", "MAC", "NETWORK"} and len(value) >= 4:
                broad.append(value)
            else:
                bounded.append(value)
        pieces = []
        if broad:
            pieces.append("(?:" + "|".join(
                re.escape(v) for v in sorted(broad, key=len, reverse=True)) + ")")
        if bounded:
            pieces.append(r"(?<![^\W_])(?:" + "|".join(
                re.escape(v) for v in sorted(bounded, key=len, reverse=True)) + r")(?![^\W_])")
        pattern = re.compile("|".join(pieces), re.I)

        def replace(match):
            return "[REDACTED-" + lookup.get(match.group(0).lower(), "PERSONAL") + "]"

        return outside_marks(text, lambda part: pattern.sub(replace, part))

    def home_paths(self, text):
        text = text.replace(BACKSLASH + "/", "/")
        text = re.sub(r"(?i)%2f(?:home|users)%2f[^/%\s" + QUOTES + "]+", "~", text)
        text = re.sub(r"(?<=~)%2[fF]", "/", text)
        end = r"""(?=$|[\s/ ,;:)\]}><"'])"""
        for home in sorted(self.homes, key=len, reverse=True):
            text = re.sub(re.escape(home) + end, "~", text)
        text = HOME.sub("~", text)
        text = re.sub(r"(?<![A-Za-z0-9_.-])/root" + end, "~", text)
        text = re.sub(r"(?<![\w~])~[A-Za-z_][A-Za-z0-9_.-]*(?=/|$)", "~", text)
        return text

    @staticmethod
    def addresses(text):
        text = MAC.sub("[REDACTED-MAC]", text)
        text = CISCO_MAC.sub("[REDACTED-MAC]", text)
        text = UUID.sub("[REDACTED-ID]", text)
        text = LONG_HEX.sub("[REDACTED-ID]", text)

        def ipv6(match):
            candidate = match.group(0)
            trailing = ""
            while candidate.endswith(".") or (
                    candidate.endswith(":") and not candidate.endswith("::")):
                trailing = candidate[-1] + trailing
                candidate = candidate[:-1]
            address = candidate.split("%")[0].split("/")[0]
            try:
                ipaddress.IPv6Address(address)
            except ValueError:
                # A leading label separator can join the address to punctuation.
                return match.group(0)
            return "[REDACTED-IP]" + trailing

        def ipv4(match):
            address = match.group(0).split("/")[0]
            if all(int(part) <= 255 for part in address.split(".")):
                return "[REDACTED-IP]"
            return match.group(0)

        text = IPV6_CANDIDATE.sub(ipv6, text)
        return IPV4.sub(ipv4, text)

    def text(self, value):
        text = ANSI.sub("", str(value))
        text = "".join(ch for ch in text
                       if ord(ch) in (9, 10) or (32 <= ord(ch) and ord(ch) != 127))
        text = self.home_paths(text)

        for kind, pattern in LABELED:
            def replace(match, kind=kind):
                found = match.group(2)
                quote = found[0] if found[:1] and found[0] in QUOTES else ""
                if not quote and found.lower() in {"none", "null", "unknown", "--"}:
                    return match.group(0)
                if not quote or len(found) >= 2:
                    inner = found[1:-1] if quote else found
                    if not MARK.fullmatch(inner):
                        self.add(inner, kind)
                return match.group(1) + quote + "[REDACTED-" + kind + "]" + quote
            text = pattern.sub(replace, text)

        text = outside_marks(text, self.addresses)
        return self.known_values(text)

    def __call__(self, value):
        self.learn(value)
        return self.walk(value)

    def walk(self, value):
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                kind = field_kind(key)
                clean_key = self.text(key)
                if kind and item is not None and item != "":
                    result[clean_key] = "[REDACTED-" + kind + "]"
                else:
                    result[clean_key] = self.walk(item)
            return result
        if isinstance(value, (list, tuple)):
            return [self.walk(item) for item in value]
        if isinstance(value, str):
            return self.text(value)
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            clean = self.text(value)
            return value if clean == str(value) else clean
        return self.text(value)


def redact(value):
    return Redactor()(value)
