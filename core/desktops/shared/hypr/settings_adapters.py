"""Adapters for demiArch settings, keyed by the Settings search index ids (#700).

The index comes from settings_search.build_index(). It is static and has no live values.
Each adapter reads the current value through the backend that owns the setting.
Writes go through the existing backend CLIs.
"""
import argparse
import contextlib
import datetime
import fcntl
import importlib.machinery
import importlib.util
import json
import math
import os
import subprocess
import sys
import threading
import uuid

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


_UNSET = object()


def same_setting_value(current, expected):
    if isinstance(current, bool) or isinstance(expected, bool):
        return type(current) is bool and type(expected) is bool and current == expected
    return current == expected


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

    def trail_values(self):
        ct = trails_module()
        try:
            settings = ct._saved(ct.paths()["settings"])
            state = ct.status(runtime=False)
            entries = ct.discover()
            ct.recover_sprite_preset(entries, settings["preset"])
            preset = ct.effective_preset(entries, state["preset"], state.get("overrides", {}),
                                         sprite_fallback=True)
        except (ct.TrailError, OSError):
            return {}
        mode = preset["mode"]
        return {
            "trails-enabled": state["enabled"],
            "trails-preset": state["preset"],
            "trails-size": preset["ribbon"]["start_width"] if mode == "ribbon" else preset["size"],
            "trails-amount": preset[mode][ct._amount_field(preset)],
            "trails-fade": preset["lifetime_ms"],
        }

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
        if any(entry["page"] == "cursor" and entry["kind"] == "panel"
               and entry["widget"] in TRAIL_WRITES for entry in entries):
            snap["cursor"].update(self.trail_values())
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


NEVER_PAGES = {
    "displays", "network", "bluetooth", "sound", "login", "startup", "updates",
}
IMPORT_IDS = {"cursor/import-theme", "cursor/packs"}
BAR_WRITES = {
    "bar_height", "show_top", "show_bottom", "auto_hide", "follow_dragged_window",
    "hover_previews", "chrome_dnd", "spatial_taskbar_order", "edge_flush",
    "border_size", "rounding", "animate_border_angle", "rounding_power",
    "outer_border_ring",
}
CLOCK_WRITES = {
    "hour": "hour",
    "seconds": "seconds",
    "date-style": "date_style",
    "custom_date": "custom_date",
    "custom_time": "custom_time",
}
CURSOR_WRITES = {"size": "size", "theme": "theme"}
TRAIL_WRITES = {
    "trails-enabled": "enabled",
    "trails-preset": "preset",
    "trails-size": "size",
    "trails-amount": "amount",
    "trails-fade": "fade",
}


def trails_module():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import cursor_trails
    return cursor_trails
# Values some backend CLIs would treat as options rather than as values.
RESERVED = {
    "hyprland": {"--dry-run"},
    "bar": {"--dry-run", "--json", "--help", "-h"},
    "clock": {"--json"},
    "notifications": {"--dry-run", "dry-run", "--anchor", "--json", "--dump"},
    "cursor": {"--json"},
}


def text_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list) and len(value) == 2 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
        return f"{value[0]},{value[1]}"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def has_control_characters(value):
    """True if value contains a string, including dict keys, with C0 controls or DEL."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if any(ord(char) < 0x20 or ord(char) == 0x7F for char in item):
                return True
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            for name, nested in item.items():
                pending.append(name)
                pending.append(nested)
    return False


def undo_call(key, value, advanced=False):
    call = ("set_setting(key=" + json.dumps(key, ensure_ascii=False)
            + ", value=" + json.dumps(value, ensure_ascii=False))
    if advanced:
        call += ", allow_advanced=true"
    return call + ")"


class Writer(Adapters):
    def __init__(self, registry=None):
        super().__init__(registry)
        self.lock = threading.RLock()
        self._depth = 0

    def card_keys(self):
        return set(self.registry.hypr.tiling_card_keys())

    def classify(self, entry):
        """Return (backend, backend key) or (None, reason)."""
        ident = entry["id"]
        page = entry["page"]
        setting = entry["widget"]
        if entry["kind"] == "page" or setting == "reset" or ident.endswith("/reset"):
            return None, "reset actions and pages cannot be changed here"
        if page in NEVER_PAGES:
            return None, f"{page} settings cannot be changed here"
        if ident in IMPORT_IDS:
            return None, "import actions cannot be changed here"
        related = entry.get("key") or ""
        try:
            owned = self.card_keys()
        except Exception:
            return None, "the tiling layout keys could not be read"
        # A Hyprland key shown on another page keeps the restrictions of every page it is on.
        for other in self.registry.index:
            if related and other is not entry and (other["id"] == related or other.get("key") == related):
                if other["page"] in NEVER_PAGES or other["id"] in IMPORT_IDS:
                    return None, f"{ident} cannot be changed here"
        keys = {k.replace(".", ":") if k == related or k == ident else k
                for k in (related, ident, setting)}
        if ({related, ident, setting} | keys) & owned:
            return None, (
                f"{ident} is set by the tiling layout card in Settings > Windows "
                "(or tiling-layout.py set KEY VALUE)"
            )
        if entry["kind"] == "hyprland":
            return "hyprland", related
        if page == "bar" and setting in BAR_WRITES:
            return "bar", setting
        if page == "datetime" and setting in CLOCK_WRITES:
            return "clock", CLOCK_WRITES[setting]
        if page == "notifications" and setting == "popup-position":
            return "notifications", "popup-position"
        if page == "cursor" and entry["kind"] == "panel" and setting in TRAIL_WRITES:
            return "cursor-trails", TRAIL_WRITES[setting]
        if page == "cursor" and setting in CURSOR_WRITES:
            return "cursor", CURSOR_WRITES[setting]
        if page == "windows" and related in self.registry.hypr.BY_KEY:
            return "hyprland", related
        return None, f"{ident} is not in the writable settings list"

    def is_advanced(self, entry):
        if entry["advanced"]:
            return True
        related = entry.get("key") or ""
        return bool(related) and any(
            other["advanced"] for other in self.registry.index
            if other["id"] == related or other.get("key") == related)

    def current(self, entry):
        return self.live_value(entry, self.snapshot([entry]))

    def command(self, backend, key, value):
        value = text_value(value)
        if backend == "hyprland":
            return ["bash", script("hyprland-settings.sh"), "set", key, value]
        if backend == "bar":
            return ["bash", script("bar.sh"), "set", key, value]
        if backend == "notifications":
            return ["bash", script("notifications.sh"), "set", value]
        if backend == "clock":
            return ["bash", os.path.join(TOOLS, "clock"), "format", "set", key, value]
        if backend == "cursor":
            return ["python3", script("cursor-settings.py"), "set", key, value]
        raise ValueError("no backend")

    def trail_args(self, key, value):
        if key == "enabled":
            if not isinstance(value, bool):
                raise ValueError("cursor trails enabled expects true or false")
            argv = ["on" if value else "off"]
        elif key == "preset":
            if not isinstance(value, str) or not value or value.startswith("-"):
                raise ValueError("cursor trail preset expects a preset ID")
            argv = ["set", value]
        elif key in ("size", "amount", "fade"):
            if value == "default":
                argv = ["config", key, "default"]
            elif isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"cursor trail {key} expects a number or default")
            else:
                argv = ["config", key, str(value)]
        else:
            raise ValueError(f"unknown cursor trail setting: {key}")
        return trails_module().parser().parse_args(argv)

    def preview_backend(self, backend, key, value):
        if backend == "cursor-trails":
            ct = trails_module()
            try:
                args = self.trail_args(key, value)
                args.dry_run = True
                ct.change_settings(args)
            except (ct.TrailError, OSError, ValueError) as err:
                return 1, str(err)
            return 0, ""
        if backend in ("hyprland", "bar", "notifications"):
            code, out, err = run(self.command(backend, key, value) + ["--dry-run"])
            return code, (err or out).strip()
        if backend == "clock":
            clock = load_module("clock_format.py")
            try:
                clock.parse_value(key, text_value(value))
            except ValueError as err:
                return 1, str(err)
            return 0, ""
        if backend == "cursor":
            cursor = load_module("cursor-settings.py")
            try:
                if key == "size":
                    number = int(text_value(value).strip(), 10)
                    if number != 0 and not 12 <= number <= 128:
                        return 1, "size: expected 0 (follow the cursor size) or 12-128"
                    store_key = cursor.SETTING_KEYS["size"]
                    self.registry.hypr.validate_value(store_key, number)
                elif key == "theme":
                    if not isinstance(value, str):
                        return 1, "theme: expected a cursor theme name"
                    if cursor.find_theme(value.strip()) is None:
                        return 1, f"cursor theme not installed: {value}"
                    self.registry.hypr.validate_value(cursor.SETTING_KEYS["theme"], value.strip())
                else:
                    return 1, f"unknown cursor setting: {key}"
            except (ValueError, cursor.CursorError) as err:
                return 1, str(err)
            return 0, ""
        return 1, "no backend"

    def apply_backend(self, backend, key, value):
        return run(self.command(backend, key, value), timeout=60)

    @staticmethod
    def audit_path():
        state = os.environ.get("XDG_STATE_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "state")
        return os.path.join(state, "demiarch", "settings-mcp.log")

    @contextlib.contextmanager
    def transaction(self):
        # Serialize writes and undo across server processes sharing the audit log.
        with self.lock:
            if self._depth:
                yield
                return
            folder = os.path.dirname(self.audit_path())
            fd = None
            try:
                fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            except OSError:
                # The first write creates the folder; audit() reports any other error.
                try:
                    os.makedirs(folder, mode=0o700, exist_ok=True)
                    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
                except OSError:
                    fd = None
            try:
                if fd is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
            finally:
                if fd is not None:
                    os.close(fd)

    def audit(self, record):
        path = self.audit_path()
        folder = os.path.dirname(path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line)

    def set_setting(self, key, value, preview=False, allow_advanced=False, detail=False,
                    expect=_UNSET):
        with self.transaction():
            return self._set_setting(key, value, preview, allow_advanced, detail, expect)

    def _set_setting(self, key, value, preview=False, allow_advanced=False, detail=False,
                     expect=_UNSET, undo_of=None):
        with self.lock:
            entry = self.registry.resolve(key) if isinstance(key, str) else None
            record = {
                "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "key": entry["id"] if entry is not None else str(key)[:200],
                "mode": "undo" if undo_of is not None and preview is not True else
                        ("preview" if preview is True else "apply"),
            }
            if undo_of is not None:
                record["undo_of"] = undo_of

            def finish(result, outcome, extra=None):
                record["result"] = outcome
                if extra:
                    record["error"] = extra
                try:
                    self.audit(record)
                except OSError as err:
                    if outcome == "applied":
                        result["warning"] = f"the change was applied, but the audit log failed: {err}"
                return result

            def refuse(message):
                return finish({"error": message}, "refused", message)

            if has_control_characters(value):
                return refuse("value must not contain control characters (below U+0020 or U+007F)")
            if not all(isinstance(flag, bool) for flag in (preview, allow_advanced, detail)):
                return refuse("preview, allow_advanced and detail must be booleans")
            if entry is None or entry["kind"] == "page":
                return refuse(f"unknown setting: {key}")

            backend, target = self.classify(entry)
            if backend is None:
                # Let the Hyprland CLI make its own refusal for keys owned by the tiling card.
                related = entry.get("key") or ""
                try:
                    tiled = related in self.card_keys()
                except Exception:
                    tiled = False
                if tiled and related in self.registry.hypr.BY_KEY:
                    code, out, err = run([
                        "bash", script("hyprland-settings.sh"), "set", related,
                        text_value(value).replace("\x00", ""), "--dry-run"])
                    if code != 0 and (err or out).strip():
                        return refuse((err or out).strip())
                return refuse(target)

            advanced = self.is_advanced(entry)
            if advanced and not allow_advanced:
                return refuse(
                    f"{entry['id']} is an Advanced setting; set allow_advanced to true to change it")

            if value is None or not isinstance(value, (str, bool, int, float, list, dict)):
                return refuse("value must be a string, number, boolean, list or object")
            raw = text_value(value)
            if "\x00" in raw or len(raw) > 4096:
                return refuse("value contains a NUL byte or is too long")
            if isinstance(value, float) and not math.isfinite(value):
                return refuse("value must be a finite number")
            if raw in RESERVED.get(backend, ()) or (
                    backend == "notifications" and raw.startswith("--anchor=")):
                return refuse(f"value {raw!r} is reserved by the backend CLI")

            old = self.current(entry)
            record["old_value"] = old
            if expect is not _UNSET and not same_setting_value(old, expect):
                return refuse(f"{entry['id']} was changed elsewhere; nothing was changed")
            code, message = self.preview_backend(backend, target, value)
            if code != 0:
                return refuse(message or f"{entry['id']}: invalid value")

            proposed = value
            if backend == "hyprland":
                try:
                    proposed = self.registry.hypr.validate_value(target, raw)
                except ValueError as err:
                    return refuse(str(err))
            elif backend == "clock":
                proposed = load_module("clock_format.py").parse_value(target, raw)
            elif backend == "cursor":
                proposed = int(raw.strip(), 10) if target == "size" else raw.strip()
            elif backend == "bar":
                code, out, err = run(self.command(backend, target, value) + ["--dry-run", "--json"])
                data = parse_json(out) if code == 0 else None
                if isinstance(data, dict) and "value" in data:
                    proposed = data["value"]
                    if isinstance(old, bool):
                        if isinstance(value, (int, float)) and not isinstance(value, bool):
                            return refuse(f"{target} expects a boolean")
                    elif isinstance(old, (int, float)):
                        try:
                            if isinstance(value, bool):
                                raise ValueError
                            requested = float(raw)
                        except ValueError:
                            return refuse(f"{target} expects a number")
                        # The bar backend clamps out-of-range values; report them as invalid here.
                        if not math.isfinite(requested) or proposed != requested:
                            return refuse(f"{target}: {raw} is outside the allowed range")
                elif code != 0:
                    return refuse((err or out).strip() or f"{entry['id']}: invalid value")

            if old is None:
                return refuse(f"the current value of {entry['id']} could not be read")
            old_raw = text_value(old)
            if old_raw in RESERVED.get(backend, ()):
                return refuse(f"the current value of {entry['id']} cannot be restored through set_setting")
            code, message = self.preview_backend(backend, target, old)
            if code != 0:
                return refuse(
                    f"the current value of {entry['id']} cannot be restored through set_setting: {message}")

            trail_before = None
            if backend == "cursor-trails":
                ct = trails_module()
                try:
                    trail_before = ct.saved_config()
                    if self.current(entry) != old:
                        return refuse(f"{entry['id']} was changed elsewhere; nothing was changed")
                except (ct.TrailError, OSError) as err:
                    return refuse(str(err))
                record["old_config"] = trail_before

            undo = undo_call(entry["id"], old, advanced)
            result = {
                "old_value": old,
                "new_value": proposed,
                "type": self.entry_type(entry, proposed),
                "undo": undo,
            }
            record["new_value"] = proposed
            if not preview:
                # Make sure the audit log is writable before changing anything.
                record["write_id"] = uuid.uuid4().hex
                record["backend"] = backend
                record["backend_key"] = target
                try:
                    self.audit(dict(record, result="pending"))
                except OSError as err:
                    return {"error": f"the audit log is not writable; nothing was changed: {err}"}
                if expect is not _UNSET and not same_setting_value(self.current(entry), expect):
                    return refuse(f"{entry['id']} was changed elsewhere; nothing was changed")
                if backend == "cursor-trails":
                    args = self.trail_args(target, value)
                    args.expected_config = trail_before
                    try:
                        changed = ct.change_settings(args)
                        record["new_config"] = changed["saved_config"]
                        code, out, err = 0, "", ""
                    except (ct.TrailError, OSError, ValueError) as error:
                        code, out, err = 1, "", str(error)
                else:
                    code, out, err = self.apply_backend(backend, target, value)
                if code != 0:
                    message = (err or out).strip() or f"{entry['id']}: the backend failed"
                    return finish({"error": message}, "failed", message)
                new = self.current(entry)
                if new is not None:
                    result["new_value"] = new
                    record["new_value"] = new
                    result["type"] = self.entry_type(entry, new)
            else:
                result["preview"] = True

            if detail:
                result.update({
                    "key": entry["id"],
                    "backend": backend,
                    "backend_key": target,
                    "advanced": advanced,
                    "label": entry["label"],
                    "description": entry["description"],
                })
            if preview:
                return finish(result, "preview")
            result["write_id"] = record["write_id"]
            if backend == "cursor-trails":
                result["undo"] = "undo(write_id=" + json.dumps(record["write_id"]) + ")"
            return finish(result, "applied")

    def _undo_trails(self, entry, selected):
        """Restore every cursor trail setting saved before the selected write."""
        ct = trails_module()
        before, after = selected.get("old_config"), selected.get("new_config")
        if not isinstance(before, dict) or not isinstance(after, dict):
            return {"error": f"{selected['write_id']} does not have a recorded cursor trail "
                             "configuration; nothing was changed"}
        record = {
            "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "key": entry["id"],
            "mode": "undo",
            "undo_of": selected["write_id"],
            "old_value": selected.get("new_value"),
            "new_value": selected.get("old_value"),
            "write_id": uuid.uuid4().hex,
            "backend": "cursor-trails",
            "backend_key": selected.get("backend_key"),
            "old_config": after,
            "new_config": before,
        }

        def fail(message, outcome):
            try:
                self.audit(dict(record, result=outcome, error=message))
            except OSError:
                pass
            return {"error": message}

        try:
            settings = ct._validate_saved(before.get("settings"))
            exists = before.get("exists")
            if not isinstance(exists, bool):
                raise ct.TrailError("invalid recorded cursor trail configuration")
            args = argparse.Namespace(command="restore", settings=settings, settings_exists=exists,
                                      expected_config=after, dry_run=True)
            ct.change_settings(args)
        except (ct.TrailError, OSError) as err:
            return fail(str(err), "refused")
        try:
            self.audit(dict(record, result="pending"))
        except OSError as err:
            return {"error": f"the audit log is not writable; nothing was changed: {err}"}
        args.dry_run = False
        try:
            ct.change_settings(args)
        except (ct.TrailError, OSError) as err:
            return fail(str(err), "failed")
        current = self.current(entry)
        result = {
            "old_value": selected.get("new_value"),
            "new_value": current,
            "type": self.entry_type(entry, current),
            "write_id": record["write_id"],
        }
        try:
            self.audit(dict(record, result="applied"))
        except OSError as err:
            result["warning"] = f"the change was applied, but the audit log failed: {err}"
        return result

    def undo(self, write_id=None):
        """Restore the old value of the latest remaining write, or of one given write."""
        if write_id is not None and (not isinstance(write_id, str) or not write_id):
            return {"error": "write_id must be a non-empty string"}
        with self.transaction():
            writes = {}
            undone = set()
            path = self.audit_path()
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                return {"error": "there is no recorded change to undo"}
            with os.fdopen(fd, "r", encoding="utf-8") as fh:
                lines = fh.read().split("\n")
            for number, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    return {"error": f"the audit log line {number} is not valid JSON; nothing was changed"}
                if not isinstance(record, dict):
                    return {"error": f"the audit log line {number} is not a record; nothing was changed"}
                if record.get("mode") not in ("apply", "undo"):
                    continue
                ident = record.get("write_id")
                outcome = record.get("result")
                if ident is None:
                    # Changes recorded before write ids were added.
                    if record.get("mode") == "apply" and outcome == "applied":
                        ident = f"legacy-{number}"
                        writes[ident] = dict(record, write_id=ident)
                    continue
                if outcome in ("pending", "applied"):
                    writes[ident] = record
                elif outcome in ("failed", "refused"):
                    writes.pop(ident, None)
                if outcome == "applied" and record.get("mode") == "undo":
                    undone.add(record.get("undo_of"))

            def available(record):
                return record.get("mode") == "apply" and record["write_id"] not in undone

            if write_id is None:
                selected = next((r for r in reversed(list(writes.values())) if available(r)), None)
                if selected is None:
                    return {"error": "there is no recorded change to undo"}
            else:
                selected = writes.get(write_id)
                if selected is None:
                    return {"error": f"unknown write id: {write_id}"}
                if selected.get("mode") == "undo":
                    return {"error": f"{write_id} is an undo; choose the original write"}
                if write_id in undone:
                    return {"error": f"{write_id} has already been undone"}

            ident = selected["write_id"]
            entry = self.registry.resolve(selected.get("key"))
            if entry is None or entry["kind"] == "page":
                return {"error": f"unknown setting: {selected.get('key')}"}
            old = selected.get("old_value")
            expected = selected.get("new_value")
            if old is None or expected is None:
                return {"error": f"{ident} does not have recorded values; nothing was changed"}
            backend, target = self.classify(entry)
            if backend is None:
                return {"error": target}

            def same_target(record):
                # All cursor trail controls share one saved configuration.
                if backend == "cursor-trails":
                    return record.get("backend") == backend
                if record.get("backend") is not None:
                    return (record.get("backend"), record.get("backend_key")) == (backend, target)
                return record.get("key") == entry["id"]

            later = False
            for record in writes.values():
                if record["write_id"] == ident:
                    later = True
                    continue
                if later and available(record) and same_target(record):
                    return {"error": (
                        f"{entry['id']} has a later change ({record['write_id']}); "
                        "undo that change first")}

            if backend == "cursor-trails":
                result = self._undo_trails(entry, selected)
            else:
                result = self._set_setting(
                    entry["id"], old, allow_advanced=self.is_advanced(entry),
                    expect=expected, undo_of=ident)
            if "error" not in result:
                result["undone"] = ident
            return result
