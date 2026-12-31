#!/usr/bin/env python3
"""Global application menu registrar and Waybar bridge for demiArch.

Owns com.canonical.AppMenu.Registrar on the session D-Bus, tracks Hyprland's active window,
resolves menus exported over com.canonical.dbusmenu or org.gtk.Menus / org.gtk.Actions, and
writes pre-rendered Waybar JSON files into $XDG_RUNTIME_DIR/demiarch-appmenu/ before signalling
Waybar (SIGRTMIN+10). title.json always carries the active window title, whether or not the app
exports a menu, so the top-left pill always reads dA + active window title, followed by the
app's menu labels (File, Edit, …) when it exports one. When it exports none, every menu slot is
empty (hidden by Waybar).

  appmenu.py daemon             run the registrar + Hyprland watcher (one copy per session)
  appmenu.py popup <slot>       open a GTK3 layer-shell popup menu for top-level slot 0..7
  appmenu.py slot <0..7|title>  print the current Waybar JSON for a slot (debugging/tests)
"""
import fcntl
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

MAX_SLOTS = 8
MAX_TITLE_LEN = 60
WAYBAR_SIGNAL = 10
BAR_TOP_OFFSET = 54  # 8px top margin + 44px bar height + 2px gap
RECONNECT_MIN_MS = 500
RECONNECT_MAX_MS = 5000

# Estimated geometry of the top-left pill, used to place the popup under the clicked menu.
# Maple Mono NF at 14px is monospace, about 8.4px per character. These are estimates: Waybar
# does not expose per-module coordinates to on-click handlers.
BAR_MARGIN_LEFT = 12
PILL_BORDER = 2
MODULE_SPACING = 6
CHAR_PX = 8.4
SETTINGS_WIDTH = 20 + 2 * 9.0   # dA: 10px padding each side, bold, ~9px per character
TITLE_PADDING = 20             # #custom-window-title padding 0 10px
MENU_PADDING = 16              # #custom-menu-N padding 0 8px

REGISTRAR_BUS_NAME = "com.canonical.AppMenu.Registrar"
REGISTRAR_OBJ_PATH = "/com/canonical/AppMenu/Registrar"
REGISTRAR_XML = """
<node>
  <interface name="com.canonical.AppMenu.Registrar">
    <method name="RegisterWindow">
      <arg name="windowId" type="u" direction="in"/>
      <arg name="menuObjectPath" type="o" direction="in"/>
    </method>
    <method name="UnregisterWindow">
      <arg name="windowId" type="u" direction="in"/>
    </method>
    <method name="GetMenuForWindow">
      <arg name="windowId" type="u" direction="in"/>
      <arg name="service" type="s" direction="out"/>
      <arg name="menuObjectPath" type="o" direction="out"/>
    </method>
    <method name="GetMenus">
      <arg name="menus" type="a(uso)" direction="out"/>
    </method>
    <signal name="WindowRegistered">
      <arg name="windowId" type="u"/>
      <arg name="service" type="s"/>
      <arg name="menuObjectPath" type="o"/>
    </signal>
    <signal name="WindowUnregistered">
      <arg name="windowId" type="u"/>
    </signal>
  </interface>
</node>
"""

SHORTCUT_KEY_MAP = {
    "Control": "Ctrl",
    "Control_L": "Ctrl",
    "Control_R": "Ctrl",
    "Shift": "Shift",
    "Alt": "Alt",
    "Super": "Super",
    "Meta": "Super",
    "Return": "Enter",
    "Escape": "Esc",
    "BackSpace": "Backspace",
    "Delete": "Del",
}


# ── Pure helpers (no D-Bus or GTK needed; covered by core/tests/test-appmenu.py) ──────────
def state_dir():
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(base, "demiarch-appmenu")


def clean_label(raw):
    """Strip GTK (_) and Qt (&) mnemonic markers while keeping escaped __ and &&."""
    if not raw:
        return ""
    text = str(raw)
    text = text.replace("__", "\x00").replace("&&", "\x01")
    text = re.sub(r"_(?=[^\s_])", "", text)
    text = re.sub(r"&(?=[^\s&])", "", text)
    text = text.replace("\x00", "_").replace("\x01", "&")
    return " ".join(text.split())


def format_shortcut(shortcut):
    """Format a com.canonical.dbusmenu shortcut (array of key arrays) as e.g. 'Ctrl+S'."""
    if not shortcut or not isinstance(shortcut, (list, tuple)):
        return ""
    first = shortcut[0]
    if not first or not isinstance(first, (list, tuple)):
        return ""
    parts = []
    for key in first:
        k = str(key)
        parts.append(SHORTCUT_KEY_MAP.get(k, k.upper() if len(k) == 1 else k))
    return "+".join(parts)


def truncate_title(title, max_len=MAX_TITLE_LEN):
    text = " ".join((title or "").split())
    if len(text) <= max_len:
        return text
    return text[: max(1, max_len - 1)].rstrip() + "…"


def hyprland_socket_path(runtime, signature):
    return os.path.join(runtime, "hypr", signature, ".socket2.sock")


def next_backoff_ms(delay_ms, minimum=RECONNECT_MIN_MS, maximum=RECONNECT_MAX_MS):
    """Double a reconnect delay, clamped between minimum and maximum."""
    return max(minimum, min(maximum, int(delay_ms) * 2))


def popup_action(existing_slot, slot_index):
    """What a popup click does when a popup for existing_slot is open (None: nothing open).

    Returns "toggle" (same slot clicked again: close it and open nothing), "replace"
    (another slot: close the open one and open this slot) or "open".
    """
    if existing_slot is None:
        return "open"
    return "toggle" if int(existing_slot) == int(slot_index) else "replace"


def popup_left_margin(slot_index, title_text="", state_slots=None):
    """Estimate the popup's left margin so it opens under menu slot slot_index.

    Layout: bar margin, pill border, dA, then the window title (when shown), then the menu
    slots, with MODULE_SPACING between modules.
    """
    x = BAR_MARGIN_LEFT + PILL_BORDER + SETTINGS_WIDTH
    title = truncate_title(title_text or "")
    if title:
        x += MODULE_SPACING + TITLE_PADDING + len(title) * CHAR_PX
    slots = state_slots or []
    for i in range(max(0, min(int(slot_index), len(slots)))):
        entry = slots[i] or {}
        if entry.get("overflow"):
            label = "»"
        else:
            label = clean_label((entry.get("item") or {}).get("label", ""))
        x += MODULE_SPACING + MENU_PADDING + max(1, len(label)) * CHAR_PX
    x += MODULE_SPACING
    return int(round(x))


class RegistrarStore:
    """In-memory com.canonical.AppMenu.Registrar table + Hyprland window matcher."""

    def __init__(self):
        self._entries = {}  # window_id -> dict(window_id, service, path, pid, order)
        self._seq = 0

    def register(self, window_id, service, path, pid=None):
        self._seq += 1
        self._entries[int(window_id)] = {
            "window_id": int(window_id),
            "service": str(service),
            "path": str(path),
            "pid": int(pid) if pid is not None else None,
            "order": self._seq,
        }

    def unregister(self, window_id):
        return self._entries.pop(int(window_id), None) is not None

    def unregister_service(self, service):
        gone = [wid for wid, e in self._entries.items() if e["service"] == service]
        for wid in gone:
            del self._entries[wid]
        return gone

    def get_for_window(self, window_id):
        entry = self._entries.get(int(window_id))
        if not entry:
            return ("", "/")
        return (entry["service"], entry["path"])

    def get_all(self):
        return [(e["window_id"], e["service"], e["path"]) for e in self._entries.values()]

    def match_active_window(self, active_window, service_pids=None):
        """Return the best registered entry for a Hyprland activewindow dict, or None."""
        if not active_window or not self._entries:
            return None
        pid = active_window.get("pid")
        if pid:
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                pid = None
        if pid:
            matches = []
            for entry in self._entries.values():
                entry_pid = entry["pid"]
                if entry_pid is None and service_pids:
                    entry_pid = service_pids.get(entry["service"])
                if entry_pid == pid:
                    matches.append(entry)
            if matches:
                matches.sort(key=lambda e: e["order"], reverse=True)
                return matches[0]
        xid = active_window.get("xid")
        if xid is not None:
            try:
                entry = self._entries.get(int(xid))
                if entry:
                    return entry
            except (TypeError, ValueError):
                pass
        return None


def _unwrap_variant(val):
    """Unwrap GLib.Variant recursively when running under PyGObject; pass plain Python through."""
    if hasattr(val, "unpack"):
        return val.unpack()
    return val


def parse_dbusmenu_layout(layout_node):
    """Parse a com.canonical.dbusmenu layout tuple (id, props, children) into a MenuNode dict."""
    if not layout_node or len(layout_node) < 3:
        return None
    item_id, raw_props, raw_children = layout_node[0], layout_node[1], layout_node[2]
    props = {}
    if isinstance(raw_props, dict):
        for k, v in raw_props.items():
            props[str(k)] = _unwrap_variant(v)

    visible = props.get("visible", True)
    if visible is False:
        return None

    item_type = str(props.get("type", "standard"))
    label = clean_label(props.get("label", ""))
    enabled = bool(props.get("enabled", True))
    toggle_type = str(props.get("toggle-type", ""))
    toggle_state = int(props.get("toggle-state", -1)) if "toggle-state" in props else -1
    shortcut = format_shortcut(props.get("shortcut"))
    has_submenu = props.get("children-display") == "submenu"

    children = []
    for child in raw_children or ():
        unwrapped = _unwrap_variant(child)
        parsed = parse_dbusmenu_layout(unwrapped)
        if parsed is not None:
            children.append(parsed)

    children = _clean_separators(children)

    return {
        "id": int(item_id),
        "type": "separator" if item_type == "separator" else "item",
        "label": label,
        "enabled": enabled,
        "toggle_type": toggle_type,
        "toggle_state": toggle_state,
        "shortcut": shortcut,
        "has_submenu": has_submenu or bool(children),
        "children": children,
    }


def _clean_separators(nodes):
    cleaned = []
    for node in nodes:
        if node["type"] == "separator":
            if not cleaned or cleaned[-1]["type"] == "separator":
                continue
        cleaned.append(node)
    while cleaned and cleaned[-1]["type"] == "separator":
        cleaned.pop()
    return cleaned


def parse_gtk_menus(groups_data, root_group=0, root_menu=0, action_states=None, _seen=None):
    """Parse org.gtk.Menus.Start() output a(uuaa{sv}) into a list of MenuNode dicts."""
    index = {}
    for entry in groups_data or ():
        if len(entry) < 3:
            continue
        group_id, menu_id, items = int(entry[0]), int(entry[1]), entry[2]
        index[(group_id, menu_id)] = items or []

    action_states = action_states or {}
    seen = set() if _seen is None else _seen

    def build(group_id, menu_id):
        key = (group_id, menu_id)
        if key in seen or key not in index:
            return []
        seen.add(key)
        nodes = []
        for raw_item in index[key]:
            item = {str(k): _unwrap_variant(v) for k, v in raw_item.items()}
            if ":section" in item:
                sec_group, sec_menu = item[":section"]
                sec_nodes = build(int(sec_group), int(sec_menu))
                if sec_nodes:
                    if nodes and nodes[-1]["type"] != "separator":
                        nodes.append({
                            "id": 0, "type": "separator", "label": "", "enabled": False,
                            "toggle_type": "", "toggle_state": -1, "shortcut": "",
                            "has_submenu": False, "children": [],
                        })
                    nodes.extend(sec_nodes)
                continue

            label = clean_label(item.get("label", ""))
            action = str(item.get("action", ""))
            target = item.get("target")
            children = []
            has_submenu = False
            if ":submenu" in item:
                sub_group, sub_menu = item[":submenu"]
                has_submenu = True
                children = build(int(sub_group), int(sub_menu))

            if not label and not children:
                continue

            enabled = True
            toggle_type = ""
            toggle_state = -1
            if action:
                short_action = action.split(".", 1)[-1] if "." in action else action
                desc = action_states.get(short_action) or action_states.get(action)
                if desc is not None:
                    enabled = bool(desc.get("enabled", True))
                    state_val = desc.get("state")
                    if isinstance(state_val, bool):
                        toggle_type = "checkmark"
                        toggle_state = 1 if state_val else 0
                    elif target is not None and state_val is not None:
                        toggle_type = "radio"
                        toggle_state = 1 if state_val == target else 0

            shortcut = ""
            accel = item.get("accel")
            if isinstance(accel, str) and accel:
                shortcut = accel.replace("<Primary>", "Ctrl+").replace("<Control>", "Ctrl+")
                shortcut = shortcut.replace("<Shift>", "Shift+").replace("<Alt>", "Alt+")

            nodes.append({
                "id": 0,
                "type": "item",
                "label": label,
                "action": action,
                "target": target,
                "enabled": enabled,
                "toggle_type": toggle_type,
                "toggle_state": toggle_state,
                "shortcut": shortcut,
                "has_submenu": has_submenu,
                "children": children,
            })
        seen.discard(key)
        return _clean_separators(nodes)

    return build(int(root_group), int(root_menu))


def build_slot_outputs(top_items, window_title="", app_name="", max_slots=MAX_SLOTS):
    """Build Waybar JSON payloads for slot-0..slot-(max_slots-1), title, and popup state slots.

    When top_items is non-empty, slots hold the top-level menu labels (with slot max_slots-1
    becoming an overflow '»' menu if more than max_slots exist). When top_items is empty, every
    slot is empty. Either way title holds the active window title (empty only when there is no
    active window title), so the top-left pill always shows dA + active window title, with the
    menu labels after the title.
    """
    usable = [
        item for item in (top_items or [])
        if item.get("type") != "separator" and clean_label(item.get("label", ""))
    ]
    empty_slot = {"text": "", "class": "empty"}
    slots = [dict(empty_slot) for _ in range(max_slots)]
    state_slots = []

    full_title = " ".join((window_title or "").split())
    if full_title:
        title_payload = {
            "text": truncate_title(full_title),
            "tooltip": full_title,
            "class": "active",
        }
    else:
        title_payload = dict(empty_slot)

    if not usable:
        return slots, title_payload, state_slots

    prefix = clean_label(app_name) or truncate_title(window_title, 32) or "Application"
    if len(usable) <= max_slots:
        for i, item in enumerate(usable):
            label = clean_label(item["label"])
            slots[i] = {
                "text": label,
                "tooltip": f"{prefix} — {label}",
                "class": "menu-item",
            }
            state_slots.append({"overflow": False, "item": item})
    else:
        for i, item in enumerate(usable[: max_slots - 1]):
            label = clean_label(item["label"])
            slots[i] = {
                "text": label,
                "tooltip": f"{prefix} — {label}",
                "class": "menu-item",
            }
            state_slots.append({"overflow": False, "item": item})
        overflow_items = usable[max_slots - 1 :]
        slots[max_slots - 1] = {
            "text": "»",
            "tooltip": f"{prefix} — More menus",
            "class": "menu-item overflow",
        }
        state_slots.append({"overflow": True, "items": overflow_items})

    return slots, title_payload, state_slots


def atomic_write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_waybar_state(directory, slots, title_payload, state_meta):
    os.makedirs(directory, exist_ok=True)
    for i, slot_payload in enumerate(slots):
        atomic_write_json(os.path.join(directory, f"slot-{i}.json"), slot_payload)
    atomic_write_json(os.path.join(directory, "title.json"), title_payload)
    atomic_write_json(os.path.join(directory, "state.json"), state_meta)


def gtk_candidate_paths(bus_name, window_class=""):
    """Return likely org.gtk.Menus object paths for a GTK application bus name / class."""
    candidates = []
    for name in (bus_name, window_class):
        if not name or name.startswith(":"):
            continue
        if "." in name:
            base = "/" + name.replace(".", "/").replace("-", "_")
            for suffix in ("/menus/menubar", ""):
                p = base + suffix
                if p not in candidates:
                    candidates.append(p)
    return candidates


def read_waybar_colors():
    """Read matugen's waybar colors.css so the GTK popup matches the bar's palette."""
    found = {
        "surface": "#131318",
        "container": "#1f1f27",
        "primary": "#c1c1ff",
        "tertiary": "#f0b7d8",
        "text": "#e4e1e9",
        "muted": "#928f9a",
    }
    path = os.path.join(
        os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
        "waybar",
        "colors.css",
    )
    try:
        with open(path, encoding="utf-8") as handle:
            for name, value in re.findall(r"@define-color\s+(\w+)\s+(#[0-9a-fA-F]{6})", handle.read()):
                if name in found:
                    found[name] = value
    except OSError:
        pass
    return found


# ── Live Hyprland / D-Bus runtime helpers ─────────────────────────────────────────────────
def hyprctl_activewindow():
    try:
        out = subprocess.run(
            ["hyprctl", "-j", "activewindow"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if out.returncode == 0 and out.stdout.strip():
            data = json.loads(out.stdout)
            return data if isinstance(data, dict) else {}
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass
    return {}


def signal_waybar():
    for cmd in (
        ["pkill", f"-RTMIN+{WAYBAR_SIGNAL}", "-f", "-u", str(os.getuid()), r"demiarch-bar\.py run"],
        ["pkill", f"-RTMIN+{WAYBAR_SIGNAL}", "-x", "-u", str(os.getuid()), "waybar"],
    ):
        try:
            subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            pass


def _dbus_call(bus, service, path, iface, method, params=None, reply_type=None, timeout_ms=1000):
    from gi.repository import Gio, GLib
    return bus.call_sync(
        service,
        path,
        iface,
        method,
        params,
        GLib.VariantType(reply_type) if reply_type else None,
        Gio.DBusCallFlags.NONE,
        timeout_ms,
        None,
    )


def fetch_dbusmenu_tree(bus, service, path, parent_id=0, depth=2):
    from gi.repository import GLib
    try:
        _dbus_call(
            bus, service, path, "com.canonical.dbusmenu", "AboutToShow",
            GLib.Variant("(i)", (int(parent_id),)), "(b)", timeout_ms=500,
        )
    except Exception:
        pass
    try:
        res = _dbus_call(
            bus, service, path, "com.canonical.dbusmenu", "GetLayout",
            GLib.Variant("(iias)", (int(parent_id), int(depth), [])),
            "(u(ia{sv}av))",
            timeout_ms=1000,
        )
    except Exception:
        return None
    if res is None:
        return None
    _rev, layout = res.unpack()
    return parse_dbusmenu_layout(layout)


def fetch_gtk_actions(bus, service, action_path):
    try:
        res = _dbus_call(
            bus, service, action_path, "org.gtk.Actions", "DescribeAll",
            None, "(a{s(bgav)})", timeout_ms=800,
        )
    except Exception:
        return {}
    if res is None:
        return {}
    raw = res.unpack()[0]
    states = {}
    for name, info in raw.items():
        enabled, _param_type, state_list = info
        states[str(name)] = {
            "enabled": bool(enabled),
            "state": state_list[0] if state_list else None,
        }
    return states


def fetch_gtk_menu_tree(bus, service, menu_path, action_path=None, groups=(0,)):
    from gi.repository import GLib
    collected = []
    started = set()
    queue = list(groups)
    while queue:
        batch = [int(g) for g in queue if int(g) not in started]
        queue.clear()
        if not batch:
            break
        started.update(batch)
        try:
            res = _dbus_call(
                bus, service, menu_path, "org.gtk.Menus", "Start",
                GLib.Variant("(au)", (batch,)), "(a(uuaa{sv}))", timeout_ms=800,
            )
        except Exception:
            break
        if res is None:
            break
        rows = res.unpack()[0]
        collected.extend(rows)
        for _g, _m, items in rows:
            for item in items:
                for ref_key in (":section", ":submenu"):
                    if ref_key in item:
                        ref_group = int(item[ref_key][0])
                        if ref_group not in started:
                            queue.append(ref_group)
    if started:
        try:
            _dbus_call(
                bus, service, menu_path, "org.gtk.Menus", "End",
                GLib.Variant("(au)", (sorted(started),)), None, timeout_ms=400,
            )
        except Exception:
            pass
    if not collected:
        return []
    action_states = fetch_gtk_actions(bus, service, action_path or menu_path)
    return parse_gtk_menus(collected, 0, 0, action_states=action_states)


class AppMenuDaemon:
    """Session D-Bus AppMenu registrar + Hyprland active-window watcher."""

    def __init__(self, bus):
        from gi.repository import Gio, GLib
        self.Gio = Gio
        self.GLib = GLib
        self.bus = bus
        self.store = RegistrarStore()
        self.service_pids = {}
        self.pid_well_known = {}  # pid -> set of well-known bus names
        self.dir = state_dir()
        self.active_window = {}
        self._layout_sub_id = None
        self._active_service = None
        self._refresh_pending = False
        self._reg_id = None
        self._name_owner_id = None
        self._sock = None
        self._sock_watch = None
        self._sock_buf = b""
        self._reconnect_pending = False
        self._reconnect_delay_ms = RECONNECT_MIN_MS

    def start(self):
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, "daemon.pid"), "w", encoding="utf-8") as f:
            f.write(f"{os.getpid()}\n")

        node_info = self.Gio.DBusNodeInfo.new_for_xml(REGISTRAR_XML)
        self._reg_id = self.bus.register_object(
            REGISTRAR_OBJ_PATH,
            node_info.interfaces[0],
            self._on_method_call,
            None,
            None,
        )
        self._name_owner_id = self.Gio.bus_own_name_on_connection(
            self.bus,
            REGISTRAR_BUS_NAME,
            self.Gio.BusNameOwnerFlags.REPLACE | self.Gio.BusNameOwnerFlags.ALLOW_REPLACEMENT,
            None,
            None,
        )
        self.bus.signal_subscribe(
            "org.freedesktop.DBus",
            "org.freedesktop.DBus",
            "NameOwnerChanged",
            "/org/freedesktop/DBus",
            None,
            self.Gio.DBusSignalFlags.NONE,
            self._on_name_owner_changed,
        )
        self._seed_bus_names()
        self._connect_hyprland_socket()
        self.refresh()

    def stop(self):
        if self._layout_sub_id:
            self.bus.signal_unsubscribe(self._layout_sub_id)
            self._layout_sub_id = None
        if self._reg_id:
            self.bus.unregister_object(self._reg_id)
            self._reg_id = None
        if self._name_owner_id:
            self.Gio.bus_unown_name(self._name_owner_id)
            self._name_owner_id = None
        try:
            os.unlink(os.path.join(self.dir, "daemon.pid"))
        except OSError:
            pass

    def _get_connection_pid(self, name):
        if name in self.service_pids:
            return self.service_pids[name]
        try:
            res = _dbus_call(
                self.bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                "org.freedesktop.DBus", "GetConnectionUnixProcessID",
                self.GLib.Variant("(s)", (name,)), "(u)", timeout_ms=400,
            )
            if res is not None:
                pid = int(res.unpack()[0])
                self.service_pids[name] = pid
                if not name.startswith(":"):
                    self.pid_well_known.setdefault(pid, set()).add(name)
                return pid
        except Exception:
            pass
        return None

    def _seed_bus_names(self):
        try:
            res = _dbus_call(
                self.bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                "org.freedesktop.DBus", "ListNames", None, "(as)", timeout_ms=800,
            )
            if res is not None:
                for name in res.unpack()[0]:
                    if not name.startswith(":") and "." in name:
                        self._get_connection_pid(name)
        except Exception:
            pass

    def _on_name_owner_changed(self, _conn, _sender, _path, _iface, _signal, params):
        name, old_owner, new_owner = params.unpack()
        if old_owner and not new_owner:
            gone = self.store.unregister_service(name)
            gone_old = self.store.unregister_service(old_owner)
            pid = self.service_pids.pop(name, None)
            self.service_pids.pop(old_owner, None)
            if pid and name in self.pid_well_known.get(pid, ()):
                self.pid_well_known[pid].discard(name)
            if gone or gone_old:
                self._schedule_refresh()
        elif new_owner and not name.startswith(":") and "." in name:
            self._get_connection_pid(name)

    def _on_method_call(self, _conn, sender, _path, _iface, method, params, invocation):
        if method == "RegisterWindow":
            window_id, obj_path = params.unpack()
            pid = self._get_connection_pid(sender)
            self.store.register(window_id, sender, obj_path, pid=pid)
            invocation.return_value(None)
            try:
                self.bus.emit_signal(
                    None, REGISTRAR_OBJ_PATH, REGISTRAR_BUS_NAME, "WindowRegistered",
                    self.GLib.Variant("(uso)", (int(window_id), str(sender), str(obj_path))),
                )
            except Exception:
                pass
            self._schedule_refresh()
        elif method == "UnregisterWindow":
            (window_id,) = params.unpack()
            if self.store.unregister(window_id):
                try:
                    self.bus.emit_signal(
                        None, REGISTRAR_OBJ_PATH, REGISTRAR_BUS_NAME, "WindowUnregistered",
                        self.GLib.Variant("(u)", (int(window_id),)),
                    )
                except Exception:
                    pass
                self._schedule_refresh()
            invocation.return_value(None)
        elif method == "GetMenuForWindow":
            (window_id,) = params.unpack()
            service, obj_path = self.store.get_for_window(window_id)
            invocation.return_value(self.GLib.Variant("(so)", (service, obj_path)))
        elif method == "GetMenus":
            menus = self.store.get_all()
            invocation.return_value(self.GLib.Variant("(a(uso))", (menus,)))
        else:
            invocation.return_dbus_error(
                "org.freedesktop.DBus.Error.UnknownMethod", f"Unknown method {method}"
            )

    def _connect_hyprland_socket(self):
        """Connect to Hyprland's event socket; on failure, retry later with a short backoff."""
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
        if not sig:
            return
        sock_path = hyprland_socket_path(runtime, sig)
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.connect(sock_path)
            sock.setblocking(False)
        except OSError:
            try:
                sock.close()
            except (OSError, UnboundLocalError):
                pass
            self._sock = None
            self._schedule_hyprland_reconnect()
            return
        self._sock = sock
        self._sock_buf = b""
        self._reconnect_delay_ms = RECONNECT_MIN_MS
        self._sock_watch = self.GLib.io_add_watch(
            sock.fileno(),
            self.GLib.IOCondition.IN | self.GLib.IOCondition.HUP | self.GLib.IOCondition.ERR,
            self._on_hyprland_event,
        )

    def _drop_hyprland_socket(self):
        if self._sock_watch:
            try:
                self.GLib.source_remove(self._sock_watch)
            except Exception:
                pass
            self._sock_watch = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _schedule_hyprland_reconnect(self):
        if self._reconnect_pending:
            return
        self._reconnect_pending = True
        self.GLib.timeout_add(self._reconnect_delay_ms, self._retry_hyprland_socket)
        self._reconnect_delay_ms = next_backoff_ms(self._reconnect_delay_ms)

    def _retry_hyprland_socket(self):
        self._reconnect_pending = False
        if self._sock is None:
            self._connect_hyprland_socket()
            if self._sock is not None:
                # Catch up on whatever changed while the socket was gone.
                self._schedule_refresh()
        return False

    def _on_hyprland_event(self, _fd, cond):
        if cond & (self.GLib.IOCondition.HUP | self.GLib.IOCondition.ERR):
            self._hyprland_socket_lost()
            return False
        try:
            chunk = self._sock.recv(4096)
        except BlockingIOError:
            return True
        except OSError:
            self._hyprland_socket_lost()
            return False
        if not chunk:
            self._hyprland_socket_lost()
            return False
        self._sock_buf += chunk
        trigger = False
        while b"\n" in self._sock_buf:
            line, self._sock_buf = self._sock_buf.split(b"\n", 1)
            event = line.decode("utf-8", "replace").split(">>", 1)[0]
            if event in ("activewindow", "activewindowv2", "windowtitle", "windowtitlev2",
                         "closewindow", "workspace", "focusedmon"):
                trigger = True
        if trigger:
            self._schedule_refresh()
        return True

    def _hyprland_socket_lost(self):
        # The watch is removed because the handler returns False; don't remove it twice.
        self._sock_watch = None
        self._drop_hyprland_socket()
        self._schedule_hyprland_reconnect()

    def _schedule_refresh(self):
        if not self._refresh_pending:
            self._refresh_pending = True
            self.GLib.timeout_add(40, self._do_scheduled_refresh)

    def _do_scheduled_refresh(self):
        self._refresh_pending = False
        self.refresh()
        return False

    def _watch_dbusmenu_updates(self, service, path):
        if self._active_service == (service, path):
            return
        if self._layout_sub_id:
            self.bus.signal_unsubscribe(self._layout_sub_id)
            self._layout_sub_id = None
        self._active_service = (service, path) if service else None
        if service and path:
            self._layout_sub_id = self.bus.signal_subscribe(
                service,
                "com.canonical.dbusmenu",
                "LayoutUpdated",
                path,
                None,
                self.Gio.DBusSignalFlags.NONE,
                lambda *_a: self._schedule_refresh(),
            )

    def _resolve_gtk_menu(self, active):
        pid = active.get("pid")
        if not pid:
            return None
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return None
        win_class = active.get("class") or active.get("initialClass") or ""
        bus_names = list(self.pid_well_known.get(pid, ()))
        if win_class and "." in win_class and win_class not in bus_names:
            bus_names.append(win_class)
        for bus_name in bus_names:
            for menu_path in gtk_candidate_paths(bus_name, win_class):
                items = fetch_gtk_menu_tree(self.bus, bus_name, menu_path, groups=(0,))
                if items:
                    action_path = (
                        menu_path[: -len("/menus/menubar")]
                        if menu_path.endswith("/menus/menubar")
                        else menu_path
                    )
                    return {
                        "backend": "gtk",
                        "service": bus_name,
                        "path": menu_path,
                        "action_path": action_path or "/",
                        "items": items,
                    }
        return None

    def refresh(self):
        active = hyprctl_activewindow()
        self.active_window = active
        title = active.get("title") or ""
        app_name = active.get("class") or active.get("initialClass") or ""

        resolved = None
        reg = self.store.match_active_window(active, self.service_pids)
        if reg:
            root = fetch_dbusmenu_tree(self.bus, reg["service"], reg["path"], parent_id=0, depth=2)
            if root and root.get("children"):
                resolved = {
                    "backend": "dbusmenu",
                    "service": reg["service"],
                    "path": reg["path"],
                    "action_path": "",
                    "items": root["children"],
                }
                self._watch_dbusmenu_updates(reg["service"], reg["path"])

        if resolved is None:
            self._watch_dbusmenu_updates(None, None)
            resolved = self._resolve_gtk_menu(active)

        top_items = resolved["items"] if resolved else []
        slots, title_payload, state_slots = build_slot_outputs(
            top_items, window_title=title, app_name=app_name, max_slots=MAX_SLOTS,
        )
        meta = {
            "backend": resolved["backend"] if resolved else "",
            "service": resolved["service"] if resolved else "",
            "path": resolved["path"] if resolved else "",
            "action_path": resolved["action_path"] if resolved else "",
            "title": title,
            "class": app_name,
            "slots": state_slots,
        }
        write_waybar_state(self.dir, slots, title_payload, meta)
        signal_waybar()


def run_daemon():
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return 0
    try:
        from gi.repository import Gio, GLib
    except (ImportError, ValueError):
        return 0

    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    lock_path = os.path.join(runtime, f"demiarch-appmenu.{os.getuid()}.lock")
    lock_file = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception:
        return 0

    daemon = AppMenuDaemon(bus)
    loop = GLib.MainLoop()

    def _quit(*_args):
        daemon.stop()
        loop.quit()

    # SIGTERM/SIGINT exit promptly even when the main thread is blocked (#561).
    try:
        _hypr = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hypr")
        _hypr = os.path.normpath(_hypr)
        if _hypr not in sys.path:
            sys.path.insert(0, _hypr)
        import demiarch_gtk as _dg
        _dg.install_shutdown_signals(on_shutdown=_quit, quit_loop=False)
    except Exception:
        signal.signal(signal.SIGTERM, _quit)
        signal.signal(signal.SIGINT, _quit)
    daemon.start()
    try:
        loop.run()
    finally:
        daemon.stop()
    return 0


# ── GTK3 Layer-Shell Popup Menu ───────────────────────────────────────────────────────────
def _activate_item(bus, meta, node):
    from gi.repository import GLib
    backend = meta.get("backend")
    service = meta.get("service")
    path = meta.get("path")
    if not service or not path:
        return
    if backend == "dbusmenu":
        try:
            _dbus_call(
                bus, service, path, "com.canonical.dbusmenu", "Event",
                GLib.Variant("(isvu)", (int(node["id"]), "clicked", GLib.Variant("s", ""), int(time.time()))),
                None, timeout_ms=800,
            )
        except Exception:
            pass
    elif backend == "gtk":
        action = node.get("action") or ""
        if not action:
            return
        short_action = action.split(".", 1)[-1] if "." in action else action
        action_path = meta.get("action_path") or path
        target = node.get("target")
        if target is None:
            params = GLib.Variant("(sava{sv})", (short_action, [], {}))
        elif isinstance(target, str):
            params = GLib.Variant("(sava{sv})", (short_action, [GLib.Variant("s", target)], {}))
        elif isinstance(target, bool):
            params = GLib.Variant("(sava{sv})", (short_action, [GLib.Variant("b", target)], {}))
        elif isinstance(target, int):
            params = GLib.Variant("(sava{sv})", (short_action, [GLib.Variant("i", target)], {}))
        else:
            params = GLib.Variant("(sava{sv})", (short_action, [], {}))
        try:
            _dbus_call(
                bus, service, action_path, "org.gtk.Actions", "Activate",
                params, None, timeout_ms=800,
            )
        except Exception:
            pass


# ── Single-instance popup lock ───────────────────────────────────────────────────────────
def _popup_is_alive(pid):
    """True if pid is a live `appmenu.py popup` process (guards against reused PIDs)."""
    try:
        pid = int(pid)
        if pid <= 0 or pid == os.getpid():
            return False
        os.kill(pid, 0)
    except (TypeError, ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            args = handle.read().split(b"\0")
    except OSError:
        return False
    return any(a.endswith(b"appmenu.py") for a in args) and b"popup" in args


def read_popup_record(path):
    """Return (pid, slot) of the recorded popup, or None."""
    try:
        with open(path, encoding="utf-8") as handle:
            parts = handle.read().split()
        return int(parts[0]), int(parts[1])
    except (OSError, ValueError, IndexError):
        return None


def _terminate_popup(pid, timeout=1.0):
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and _popup_is_alive(pid):
        time.sleep(0.02)


def claim_popup(directory, slot_index):
    """Register this process as the one popup. Returns "open", "replace" or "toggle".

    Serialized with an flock on popup.lock so two quick clicks can't both decide to open.
    A live popup for the same slot is closed and this click opens nothing (toggle); a live
    popup for another slot is closed and replaced.
    """
    os.makedirs(directory, exist_ok=True)
    pid_path = os.path.join(directory, "popup.pid")
    with open(os.path.join(directory, "popup.lock"), "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = read_popup_record(pid_path)
        existing = record[0] if record and _popup_is_alive(record[0]) else None
        action = popup_action(record[1] if existing else None, slot_index)
        if existing:
            _terminate_popup(existing)
        try:
            if action == "toggle":
                os.unlink(pid_path)
            else:
                with open(pid_path, "w", encoding="utf-8") as handle:
                    handle.write(f"{os.getpid()} {int(slot_index)}\n")
        except OSError:
            pass
        return action


def release_popup(directory):
    """Remove popup.pid if it still names this process."""
    pid_path = os.path.join(directory, "popup.pid")
    try:
        with open(os.path.join(directory, "popup.lock"), "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            record = read_popup_record(pid_path)
            if record and record[0] == os.getpid():
                os.unlink(pid_path)
    except OSError:
        pass


def run_popup(slot_index):
    state_path = os.path.join(state_dir(), "state.json")
    try:
        with open(state_path, encoding="utf-8") as handle:
            meta = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return 0

    slots = meta.get("slots") or []
    if slot_index < 0 or slot_index >= len(slots):
        return 0

    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import Gdk, Gio, Gtk, GtkLayerShell
    except (ImportError, ValueError):
        return 0

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception:
        return 0

    slot_entry = slots[slot_index]
    backend = meta.get("backend")
    service = meta.get("service")
    path = meta.get("path")

    if slot_entry.get("overflow"):
        items = []
        for top in slot_entry.get("items") or []:
            if backend == "dbusmenu":
                tree = fetch_dbusmenu_tree(bus, service, path, parent_id=top["id"], depth=-1)
                if tree:
                    items.append(tree)
            else:
                items.append(top)
    else:
        top = slot_entry.get("item") or {}
        if backend == "dbusmenu":
            tree = fetch_dbusmenu_tree(bus, service, path, parent_id=top["id"], depth=-1)
            items = tree.get("children", []) if tree else top.get("children", [])
        else:
            items = top.get("children", [])

    if not items:
        if not slot_entry.get("overflow") and slot_entry.get("item"):
            _activate_item(bus, meta, slot_entry["item"])
        return 0

    # One popup at a time: clicking the open slot again closes it; another slot replaces it.
    directory = state_dir()
    if claim_popup(directory, slot_index) == "toggle":
        return 0
    try:
        return _show_popup(slot_index, items, meta, bus)
    finally:
        release_popup(directory)


def _show_popup(slot_index, items, meta, bus):
    from gi.repository import Gdk, Gtk, GtkLayerShell

    palette = read_waybar_colors()
    _hypr = os.path.normpath(
        os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hypr")
    )
    if _hypr not in sys.path:
        sys.path.insert(0, _hypr)
    import demiarch_gtk as _dg
    css = f"""
    window {{ background: transparent; }}
    menu {{
      background-color: {palette["surface"]};
      color: {palette["text"]};
      padding: 6px 4px;
      font-family: "Maple Mono NF", "Noto Sans", sans-serif;
      font-style: italic;
      font-size: 13px;
    }}
    menuitem {{
      padding: 5px 12px;
      border-radius: 6px;
      color: {palette["text"]};
    }}
    menuitem:hover {{
      background-color: {palette["container"]};
      color: {palette["primary"]};
    }}
    menuitem:disabled {{
      color: {palette["muted"]};
    }}
    separator {{
      background-color: {palette["container"]};
      min-height: 1px;
      margin: 4px 8px;
    }}
    """.encode("utf-8") + _dg.popup_border_css(
        settings=_dg.tooltip_border_settings(),
        primary=palette["primary"],
        selectors=("menu",),
    ).encode("utf-8")
    provider = Gtk.CssProvider()
    provider.load_from_data(css)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    def build_gtk_menu(nodes):
        menu = Gtk.Menu()
        for node in nodes:
            if node["type"] == "separator":
                menu.append(Gtk.SeparatorMenuItem())
                continue
            label_text = node["label"]
            if node.get("shortcut"):
                label_text = f"{label_text}    {node['shortcut']}"
            if node.get("toggle_type") in ("checkmark", "radio"):
                mi = Gtk.CheckMenuItem(label=label_text)
                mi.set_draw_as_radio(node["toggle_type"] == "radio")
                mi.set_active(node.get("toggle_state") == 1)
            else:
                mi = Gtk.MenuItem(label=label_text)
            mi.set_sensitive(bool(node.get("enabled", True)))
            children = node.get("children") or []
            if children:
                mi.set_submenu(build_gtk_menu(children))
            else:
                mi.connect("activate", lambda _w, n=node: _activate_item(bus, meta, n))
            menu.append(mi)
        menu.show_all()
        return menu

    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_decorated(False)
    win.set_app_paintable(True)
    visual = win.get_screen().get_rgba_visual()
    if visual:
        win.set_visual(visual)
    GtkLayerShell.init_for_window(win)
    GtkLayerShell.set_layer(win, GtkLayerShell.Layer.OVERLAY)
    GtkLayerShell.set_namespace(win, "demiarch-appmenu")
    GtkLayerShell.set_anchor(win, GtkLayerShell.Edge.TOP, True)
    GtkLayerShell.set_anchor(win, GtkLayerShell.Edge.LEFT, True)
    GtkLayerShell.set_margin(win, GtkLayerShell.Edge.TOP, BAR_TOP_OFFSET)
    GtkLayerShell.set_margin(
        win,
        GtkLayerShell.Edge.LEFT,
        popup_left_margin(slot_index, meta.get("title", ""), meta.get("slots") or []),
    )
    win.set_default_size(1, 1)

    gtk_menu = build_gtk_menu(items)
    gtk_menu.connect("deactivate", lambda *_a: Gtk.main_quit())
    win.connect("destroy", lambda *_a: Gtk.main_quit())
    win.show_all()
    gtk_menu.popup_at_widget(win, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)
    # Another click (same slot: close; other slot: replace) ends this popup via SIGTERM.
    # Close on SIGTERM without GLib.unix_signal_add(), which is missing on some
    # PyGObject/GLib combinations (#565).
    try:
        _hypr = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hypr")
        _hypr = os.path.normpath(_hypr)
        if _hypr not in sys.path:
            sys.path.insert(0, _hypr)
        import demiarch_gtk as _dg
        _dg.install_shutdown_signals(
            on_shutdown=Gtk.main_quit, signals=(signal.SIGTERM,), quit_loop=False
        )
    except Exception:
        signal.signal(signal.SIGTERM, lambda *_a: Gtk.main_quit())
    Gtk.main()
    return 0


def run_slot(name):
    filename = "title.json" if name == "title" else f"slot-{name}.json"
    path = os.path.join(state_dir(), filename)
    try:
        with open(path, encoding="utf-8") as handle:
            sys.stdout.write(handle.read())
    except OSError:
        sys.stdout.write('{"text":"","class":"empty"}\n')
    return 0


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if not args or args[0] == "daemon":
        return run_daemon()
    if args[0] == "popup" and len(args) >= 2:
        try:
            idx = int(args[1])
        except ValueError:
            return 1
        return run_popup(idx)
    if args[0] == "slot" and len(args) >= 2:
        return run_slot(args[1])
    sys.stderr.write("Usage: appmenu.py {daemon|popup <0..7>|slot <0..7|title>}\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
