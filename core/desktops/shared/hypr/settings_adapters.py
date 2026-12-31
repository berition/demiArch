"""Read adapters for demiArch settings, keyed by the Settings search index ids (#700).

The index comes from settings_search.build_index(). It is static and has no live values.
Each adapter reads the current value through the backend that owns the setting. Nothing
here writes a config file.
"""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
TOOLS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "tools"))


def load_module(filename, name=None):
    name = name or ("demiarch_mcp_" + filename.replace("-", "_").removesuffix(".py"))
    if name in sys.modules:
        return sys.modules[name]
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HERE, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def run(argv, timeout=20):
    """Run a backend as an argument list. Returns (exit code, stdout, stderr)."""
    try:
        res = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=False,
            stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as err:
        return 1, "", str(err)
    return res.returncode, res.stdout, res.stderr


def script(name):
    return os.path.join(HERE, name)


class Registry:
    def __init__(self):
        self.sw = load_module("settings-window.py")
        self.search = load_module("settings_search.py")
        self.index = self.search.build_index(self.sw)
        self.by_id = {entry["id"]: entry for entry in self.index}
        self.hypr = load_module("hyprland-settings.py")

    def resolve(self, key):
        if not key:
            return None
        for item in self.index:
            if item["kind"] == "hyprland" and item["key"] == key:
                return item
        entry = self.search.resolve(self.index, key)
        if entry is not None:
            return entry
        # A panel row can also be named by the Hyprland key it edits.
        for item in self.index:
            if item.get("key") == key and item["kind"] == "panel":
                return item
        return None

    def categories(self):
        out = []
        for category, items in self.sw.CATEGORIES:
            pages = []
            for page, title, ids, _schema in items:
                pages.append({"page": page, "title": title, "ids": list(ids)})
            out.append({"category": category, "pages": pages})
        return out

    def category_of(self, page):
        for category, items in self.sw.CATEGORIES:
            for pid, _title, _ids, _schema in items:
                if pid == page:
                    return category
        return ""


def value_type(value):
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, (list, dict)):
        return "json"
    if value is None:
        return "unknown"
    return "string"


def parse_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


class Adapters:
    def __init__(self, registry=None):
        self.registry = registry or Registry()

    def hypr_values(self, keys):
        keys = [k for k in keys if k in self.registry.hypr.BY_KEY]
        if not keys:
            return {}
        try:
            return self.registry.hypr.read_settings(keys)
        except (ValueError, OSError):
            return {}

    def bar_values(self):
        code, out, _err = run(["bash", script("bar.sh"), "get", "--json"])
        data = parse_json(out) if code == 0 else None
        return data if isinstance(data, dict) else {}

    def clock_values(self):
        code, out, _err = run(["bash", os.path.join(TOOLS, "clock"), "format", "get", "--json"])
        data = parse_json(out) if code == 0 else None
        return data if isinstance(data, dict) else {}

    def cursor_values(self):
        code, out, _err = run(["python3", script("cursor-settings.py"), "status", "--json"])
        data = parse_json(out) if code == 0 else None
        return data if isinstance(data, dict) else {}

    def notification_values(self):
        code, out, _err = run(["bash", script("notifications.sh"), "status"])
        values = {}
        if code != 0:
            return values
        for line in out.splitlines():
            if line.startswith("Notification position:"):
                values["popup-position"] = line.split(":", 1)[1].strip()
            elif line.startswith("Control center:"):
                values["control-center"] = line.split(":", 1)[1].strip()
        return values

    def screensaver_values(self):
        code, out, _err = run(["bash", script("screensaver.sh"), "status"])
        values = {}
        if code != 0:
            return values
        for line in out.splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            values[key.strip()] = value.strip().split(" (")[0]
        return values

    def keyboard_values(self):
        values = {}
        code, out, _err = run(["bash", script("keyboard.sh"), "numlock", "--json"])
        data = parse_json(out) if code == 0 else None
        if isinstance(data, dict) and "value" in data:
            values["numlock"] = data["value"]
        code, out, _err = run(["bash", script("keyboard.sh"), "get"])
        if code == 0 and out.strip():
            values["caps-lock"] = out.strip()
        return values

    def login_values(self):
        code, out, _err = run(["bash", script("ly-settings.sh"), "status"])
        values = {}
        if code != 0:
            return values
        for line in out.splitlines():
            if " = " in line:
                key, value = line.split(" = ", 1)
                values[key.strip()] = value.strip()
        return values

    def startup_values(self):
        code, out, _err = run(["bash", script("startup.sh"), "status"])
        values = {}
        if code != 0:
            return values
        for line in out.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                values[key.strip()] = value.strip()
        if "start_workspace" in values:
            values["start-session"] = values["start_workspace"]
        return values

    def snapshot(self, entries):
        """Live values for entries, reading each backend once."""
        pages = {entry["page"] for entry in entries if entry["kind"] == "panel"}
        hypr_keys = []
        for entry in entries:
            if entry["kind"] == "hyprland":
                hypr_keys.append(entry["key"])
            elif entry["kind"] == "panel" and entry.get("key") in self.registry.hypr.BY_KEY:
                hypr_keys.append(entry["key"])
        snap = {"hypr": self.hypr_values(sorted(set(hypr_keys)))}
        readers = {
            "bar": self.bar_values,
            "datetime": self.clock_values,
            "cursor": self.cursor_values,
            "notifications": self.notification_values,
            "screensaver": self.screensaver_values,
            "keyboard": self.keyboard_values,
            "login": self.login_values,
            "startup": self.startup_values,
        }
        for page, reader in readers.items():
            if page in pages:
                snap[page] = reader()
        return snap

    def live_value(self, entry, snap):
        if entry["kind"] == "page":
            return None
        if entry["kind"] == "hyprland":
            info = snap.get("hypr", {}).get(entry["key"])
            return None if info is None else info["value"]
        page, setting = entry["page"], entry["widget"]
        if page == "datetime" and setting == "date-style":
            setting = "date_style"
        if page == "cursor" and setting == "morph-duration":
            setting = "morph_ms"
        table = snap.get(page)
        if isinstance(table, dict) and setting in table:
            return table[setting]
        related = entry.get("key") or ""
        info = snap.get("hypr", {}).get(related)
        if info is not None:
            return info["value"]
        return None

    def entry_type(self, entry, value):
        if entry["kind"] == "hyprland":
            opt = self.registry.hypr.BY_KEY.get(entry["key"])
            if opt:
                return opt["type"]
        related = entry.get("key") or ""
        opt = self.registry.hypr.BY_KEY.get(related)
        if opt and entry["kind"] == "panel":
            return opt["type"]
        return value_type(value)
