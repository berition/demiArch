#!/usr/bin/env python3
"""Native GTK3 Network Manager for demiArch (demiArch #50).

Reuses the shared demiArch GTK3 helper (demiarch_gtk.py) for the matugen-themed floating
window (WM_CLASS org.demiarch.float, Esc to close) and talks to NetworkManager via nmcli
with terse escaped output (-t -e yes) and safe subprocess argument lists.

  network-manager.py                     open the GTK3 Network Manager window
  network-manager.py --anchor southeast  open the bar corner panel (demiArch #122)
  network-manager.py --dump              print the parsed NetworkManager state as JSON (tests, headless)
"""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

NMCLI_TIMEOUT = 15
NMCLI_CONNECT_TIMEOUT = 35
VPN_TYPES = ("vpn", "wireguard")
WIFI_TYPES = ("802-11-wireless", "wifi")
ETHERNET_TYPES = ("802-3-ethernet", "ethernet")


# --------------------------------------------------------------------------- nmcli parsing
def split_nmcli_line(line):
    r"""Split one 'nmcli -t -e yes' line on unescaped colons, unescaping \: and \\."""
    fields = []
    buf = []
    escaped = False
    for ch in line:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if escaped:
        buf.append("\\")
    fields.append("".join(buf))
    return fields


def nmcli_binary(nmcli=None):
    return nmcli or os.environ.get("NMCLI_BIN") or shutil.which("nmcli") or "nmcli"


def run_nmcli(args, nmcli=None, timeout=NMCLI_TIMEOUT):
    """Run nmcli safely (no shell) and return (returncode, stdout, stderr)."""
    cmd = [nmcli_binary(nmcli), *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "nmcli is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "nmcli timed out"
    except OSError as exc:
        return 1, "", str(exc)


def parse_device_status(output):
    """Parse 'nmcli -t -e yes -f DEVICE,TYPE,STATE,CONNECTION device status'."""
    devices = []
    for raw in output.splitlines():
        if not raw.strip():
            continue
        parts = split_nmcli_line(raw)
        while len(parts) < 4:
            parts.append("")
        device, dev_type, state, connection = parts[0], parts[1], parts[2], parts[3]
        if not device:
            continue
        devices.append({
            "device": device,
            "type": dev_type,
            "state": state,
            "connection": connection if connection != "--" else "",
        })
    return devices


def parse_device_show(output):
    """Parse 'nmcli -t -e yes device show' into a mapping of device -> details dict."""
    details = {}
    current = None

    def blank_entry(name):
        return {
            "device": name,
            "type": "",
            "state": "",
            "connection": "",
            "hwaddr": "",
            "speed": "",
            "ipv4": [],
            "gateway4": "",
            "dns4": [],
            "ipv6": [],
            "gateway6": "",
            "dns6": [],
        }

    for raw in output.splitlines():
        if not raw.strip():
            current = None
            continue
        parts = split_nmcli_line(raw)
        if len(parts) < 2:
            continue
        key = parts[0].strip()
        value = ":".join(parts[1:]).strip()
        if value == "--":
            value = ""

        if key == "GENERAL.DEVICE":
            current = details.setdefault(value, blank_entry(value))
            continue
        if current is None:
            continue

        if key == "GENERAL.TYPE":
            current["type"] = value
        elif key == "GENERAL.STATE":
            current["state"] = value
        elif key == "GENERAL.CONNECTION":
            current["connection"] = value
        elif key == "GENERAL.HWADDR":
            current["hwaddr"] = value
        elif key == "WIRED-PROPERTIES.SPEED":
            current["speed"] = value
        elif key.startswith("IP4.ADDRESS"):
            if value:
                current["ipv4"].append(value)
        elif key == "IP4.GATEWAY":
            current["gateway4"] = value
        elif key.startswith("IP4.DNS"):
            if value:
                current["dns4"].append(value)
        elif key.startswith("IP6.ADDRESS"):
            if value:
                current["ipv6"].append(value)
        elif key == "IP6.GATEWAY":
            current["gateway6"] = value
        elif key.startswith("IP6.DNS"):
            if value:
                current["dns6"].append(value)

    return details


def parse_connections(output):
    """Parse 'nmcli -t -e yes -f NAME,UUID,TYPE,DEVICE,ACTIVE,AUTOCONNECT connection show'."""
    profiles = []
    for raw in output.splitlines():
        if not raw.strip():
            continue
        parts = split_nmcli_line(raw)
        while len(parts) < 6:
            parts.append("")
        name, uuid, conn_type, device, active, autoconnect = parts[:6]
        if not uuid and not name:
            continue
        if conn_type == "loopback":
            continue
        profiles.append({
            "name": name,
            "uuid": uuid,
            "type": conn_type,
            "device": device if device != "--" else "",
            "active": active.lower() == "yes",
            "autoconnect": autoconnect.lower() == "yes",
            "is_vpn": conn_type in VPN_TYPES or conn_type.startswith("vpn"),
            "is_wifi": conn_type in WIFI_TYPES,
            "is_ethernet": conn_type in ETHERNET_TYPES,
        })
    profiles.sort(key=lambda p: (not p["active"], p["name"].lower()))
    return profiles


def parse_wifi_list(output, saved_wifi_names=None):
    """Parse 'nmcli -t -e yes -f IN-USE,SSID,SIGNAL,SECURITY,BARS,BSSID,FREQ device wifi list'."""
    saved = set(saved_wifi_names or ())
    by_key = {}

    for raw in output.splitlines():
        if not raw.strip():
            continue
        parts = split_nmcli_line(raw)
        while len(parts) < 7:
            parts.append("")
        in_use_raw, ssid, sig_raw, security, bars, bssid, freq = parts[:7]
        in_use = in_use_raw.strip() == "*"
        try:
            signal = max(0, min(100, int(sig_raw.strip())))
        except ValueError:
            signal = 0
        sec_clean = "" if security.strip() in ("", "--") else security.strip()
        hidden = ssid == ""
        entry = {
            "ssid": ssid,
            "display_name": "<Hidden network>" if hidden else ssid,
            "hidden": hidden,
            "in_use": in_use,
            "signal": signal,
            "security": sec_clean,
            "secured": bool(sec_clean),
            "bars": bars.strip(),
            "bssid": bssid.strip(),
            "freq": freq.strip(),
            "saved": (not hidden) and (ssid in saved),
        }
        key = ("hidden", bssid.strip() or f"idx-{len(by_key)}") if hidden else ("ssid", ssid)
        prev = by_key.get(key)
        if prev is None:
            by_key[key] = entry
        elif entry["in_use"] and not prev["in_use"]:
            by_key[key] = entry
        elif entry["in_use"] == prev["in_use"] and entry["signal"] > prev["signal"]:
            by_key[key] = entry

    networks = list(by_key.values())
    networks.sort(
        key=lambda n: (
            not n["in_use"],
            n["hidden"],
            not n["saved"],
            -n["signal"],
            n["display_name"].lower(),
        )
    )
    return networks


# --------------------------------------------------------------------------- command builders
def build_wifi_radio_cmd(enabled, nmcli=None):
    return [nmcli_binary(nmcli), "radio", "wifi", "on" if enabled else "off"]


def build_wifi_rescan_cmd(nmcli=None):
    return [nmcli_binary(nmcli), "device", "wifi", "rescan"]


def build_wifi_connect_cmd(ssid, password=None, hidden=False, ifname=None, nmcli=None):
    """The open-network connect command. A password is never put on the command line;
    connect_wifi() passes it through a mode 0600 passwd-file instead."""
    cmd = [nmcli_binary(nmcli), "device", "wifi", "connect", ssid]
    if hidden:
        cmd.extend(["hidden", "yes"])
    if ifname:
        cmd.extend(["ifname", ifname])
    return cmd


def build_device_disconnect_cmd(device, nmcli=None):
    return [nmcli_binary(nmcli), "device", "disconnect", device]


def build_connection_up_cmd(uuid, nmcli=None):
    return [nmcli_binary(nmcli), "connection", "up", "uuid", uuid]


def build_connection_down_cmd(uuid, nmcli=None):
    return [nmcli_binary(nmcli), "connection", "down", "uuid", uuid]


def build_connection_delete_cmd(uuid, nmcli=None):
    return [nmcli_binary(nmcli), "connection", "delete", "uuid", uuid]


def build_connection_autoconnect_cmd(uuid, enabled, nmcli=None):
    return [
        nmcli_binary(nmcli),
        "connection",
        "modify",
        "uuid",
        uuid,
        "connection.autoconnect",
        "yes" if enabled else "no",
    ]


def build_connection_rename_cmd(uuid, name, nmcli=None):
    return [
        nmcli_binary(nmcli),
        "connection",
        "modify",
        "uuid",
        uuid,
        "connection.id",
        name,
    ]


# --------------------------------------------------------------------------- state & actions
def _clean_error(stderr, stdout="", secret=None):
    text = (stderr or stdout or "").strip()
    if secret:
        text = text.replace(secret, "***")
    if not text:
        return "NetworkManager command failed"
    first = text.splitlines()[0].strip()
    if first.startswith("Error: "):
        first = first[7:].strip()
    return first


def _is_auth_error(text):
    low = (text or "").lower()
    markers = (
        "secrets were required",
        "no secrets were provided",
        "802-11-wireless-security",
        "authentication",
        "bad password",
        "wrong password",
    )
    return any(m in low for m in markers)


def collect_state(nmcli=None, rescan=False):
    """Collect a full NetworkManager snapshot without blocking GTK."""
    rc, out, err = run_nmcli(["-t", "-e", "yes", "-f", "RUNNING", "general"], nmcli=nmcli)
    if rc == 127:
        return {
            "nm_available": False,
            "error": "nmcli is not installed. Install NetworkManager to manage connections.",
            "has_wifi": False,
            "wifi_enabled": False,
            "active_connections": [],
            "wifi_networks": [],
            "vpn_profiles": [],
            "saved_profiles": [],
        }
    if rc != 0 or out.strip().lower() != "running":
        msg = _clean_error(err, out)
        if out.strip() and out.strip().lower() != "running":
            msg = f"NetworkManager is not running ({out.strip()})."
        return {
            "nm_available": False,
            "error": msg,
            "has_wifi": False,
            "wifi_enabled": False,
            "active_connections": [],
            "wifi_networks": [],
            "vpn_profiles": [],
            "saved_profiles": [],
        }

    _, dev_out, _ = run_nmcli(
        ["-t", "-e", "yes", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"],
        nmcli=nmcli,
    )
    devices = parse_device_status(dev_out)
    has_wifi = any(d["type"] == "wifi" for d in devices)

    _, radio_out, _ = run_nmcli(["-t", "-e", "yes", "radio", "wifi"], nmcli=nmcli)
    wifi_enabled = has_wifi and (radio_out.strip().lower() == "enabled")

    _, show_out, _ = run_nmcli(["-t", "-e", "yes", "device", "show"], nmcli=nmcli)
    dev_details = parse_device_show(show_out)

    _, conn_out, _ = run_nmcli(
        ["-t", "-e", "yes", "-f", "NAME,UUID,TYPE,DEVICE,ACTIVE,AUTOCONNECT", "connection", "show"],
        nmcli=nmcli,
    )
    saved_profiles = parse_connections(conn_out)
    vpn_profiles = [p for p in saved_profiles if p["is_vpn"]]
    saved_wifi_names = {p["name"] for p in saved_profiles if p["is_wifi"]}
    profile_by_name = {p["name"]: p for p in saved_profiles}

    wifi_networks = []
    if has_wifi and wifi_enabled:
        rescan_flag = "yes" if rescan else "no"
        _, wifi_out, _ = run_nmcli(
            [
                "-t", "-e", "yes",
                "-f", "IN-USE,SSID,SIGNAL,SECURITY,BARS,BSSID,FREQ",
                "device", "wifi", "list",
                "--rescan", rescan_flag,
            ],
            nmcli=nmcli,
            timeout=NMCLI_CONNECT_TIMEOUT if rescan else NMCLI_TIMEOUT,
        )
        wifi_networks = parse_wifi_list(wifi_out, saved_wifi_names=saved_wifi_names)

    active_wifi_signal = next((n["signal"] for n in wifi_networks if n["in_use"]), None)

    active_connections = []
    for dev in devices:
        if dev["type"] in ("loopback", "wifi-p2p"):
            continue
        state_low = dev["state"].lower()
        if not (state_low.startswith("connected") or state_low.startswith("connecting")):
            continue
        info = dev_details.get(dev["device"], {})
        conn_name = dev["connection"] or info.get("connection") or dev["device"]
        prof = profile_by_name.get(conn_name)
        active_connections.append({
            "device": dev["device"],
            "type": dev["type"],
            "state": dev["state"],
            "connection": conn_name,
            "uuid": prof["uuid"] if prof else "",
            "ipv4": info.get("ipv4", []),
            "gateway4": info.get("gateway4", ""),
            "dns4": info.get("dns4", []),
            "ipv6": info.get("ipv6", []),
            "gateway6": info.get("gateway6", ""),
            "dns6": info.get("dns6", []),
            "speed": info.get("speed", ""),
            "signal": active_wifi_signal if dev["type"] == "wifi" else None,
        })

    return {
        "nm_available": True,
        "error": None,
        "has_wifi": has_wifi,
        "wifi_enabled": wifi_enabled,
        "active_connections": active_connections,
        "wifi_networks": wifi_networks,
        "vpn_profiles": vpn_profiles,
        "saved_profiles": saved_profiles,
    }


def _exec_cmd(cmd, timeout=NMCLI_TIMEOUT, secret=None):
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return {"ok": False, "error": "nmcli is not installed", "needs_password": False}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "NetworkManager timed out", "needs_password": False}
    except OSError as exc:
        return {"ok": False, "error": str(exc), "needs_password": False}

    if proc.returncode == 0:
        return {"ok": True, "error": None, "needs_password": False}
    err = _clean_error(proc.stderr, proc.stdout, secret=secret)
    return {"ok": False, "error": err, "needs_password": _is_auth_error(err)}


def set_wifi_radio(enabled, nmcli=None):
    return _exec_cmd(build_wifi_radio_cmd(enabled, nmcli=nmcli))


def rescan_wifi(nmcli=None):
    return _exec_cmd(build_wifi_rescan_cmd(nmcli=nmcli), timeout=NMCLI_CONNECT_TIMEOUT)


def _run_nmcli(cmd, timeout):
    """Run nmcli; return (returncode, stdout, stderr) or (None, "", error text)."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return None, "", "nmcli is not installed"
    except subprocess.TimeoutExpired:
        return None, "", "NetworkManager timed out"
    except OSError as exc:
        return None, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def wifi_key_mgmt(security):
    """NetworkManager key-mgmt for a scanned personal network.

    nmcli's SECURITY column reads like "WPA2", "WPA3", "WPA2 WPA3" or "WPA1 WPA2".
    A WPA3-Personal-only network (WPA3 or SAE, with no WPA1/WPA2) needs "sae";
    WPA1, WPA2, WPA2/WPA3 transition mode, and unknown security keep "wpa-psk".
    """
    tokens = set((security or "").upper().replace("/", " ").replace(",", " ").split())
    wpa3 = bool(tokens & {"WPA3", "SAE"})
    legacy = bool(tokens & {"WPA", "WPA1", "WPA2"})
    return "sae" if wpa3 and not legacy else "wpa-psk"


def _connect_wifi_with_password(ssid, password, hidden=False, ifname=None, nmcli=None, security=None):
    """Join a secured network without the password on any command line.

    A profile is added without the secret, then activated with
    `nmcli connection up ... passwd-file FILE`, where FILE is a mode 0600 temporary file
    that only this account can read. The file is removed afterwards, and the profile is
    deleted unless activation succeeded, including when writing the password file raises.
    """
    if "\n" in password or "\r" in password:
        return {"ok": False, "error": "the password cannot contain line breaks", "needs_password": True}
    binary = nmcli_binary(nmcli)
    name = f"demiarch-wifi-{os.getpid()}-{secrets.token_hex(4)}"
    add = [binary, "connection", "add", "type", "wifi", "con-name", name, "ssid", ssid,
           "--", "wifi-sec.key-mgmt", wifi_key_mgmt(security)]
    if hidden:
        add.extend(["802-11-wireless.hidden", "yes"])
    if ifname:
        add.extend(["ifname", ifname])
    code, _out, err = _run_nmcli(add, NMCLI_CONNECT_TIMEOUT)
    if code != 0:
        message = err if code is None else _clean_error(err, _out, secret=password)
        return {"ok": False, "error": message, "needs_password": _is_auth_error(message)}

    passwd_file = None
    activated = False
    code, out, err = None, "", ""
    try:
        fd, passwd_file = tempfile.mkstemp(prefix="demiarch-wifi-")
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"802-11-wireless-security.psk:{password}\n")
        up = [binary, "connection", "up", "id", name, "passwd-file", passwd_file]
        if ifname:
            up.extend(["ifname", ifname])
        code, out, err = _run_nmcli(up, NMCLI_CONNECT_TIMEOUT)
        activated = code == 0
    finally:
        if passwd_file is not None:
            try:
                os.unlink(passwd_file)
            except OSError:
                pass
        if not activated:
            # A failed or interrupted attempt leaves no half-made profile behind.
            _run_nmcli([binary, "connection", "delete", "id", name], NMCLI_TIMEOUT)
    if activated:
        return {"ok": True, "error": None, "needs_password": False}
    message = err if code is None else _clean_error(err, out, secret=password)
    return {"ok": False, "error": message, "needs_password": _is_auth_error(message)}


def connect_wifi(ssid, password=None, hidden=False, ifname=None, nmcli=None, security=None):
    if password is not None and password != "":
        return _connect_wifi_with_password(ssid, password, hidden=hidden, ifname=ifname, nmcli=nmcli,
                                           security=security)
    cmd = build_wifi_connect_cmd(ssid, hidden=hidden, ifname=ifname, nmcli=nmcli)
    return _exec_cmd(cmd, timeout=NMCLI_CONNECT_TIMEOUT, secret=password)


def disconnect_device(device, nmcli=None):
    return _exec_cmd(build_device_disconnect_cmd(device, nmcli=nmcli))


def connection_up(uuid, nmcli=None):
    return _exec_cmd(build_connection_up_cmd(uuid, nmcli=nmcli), timeout=NMCLI_CONNECT_TIMEOUT)


def connection_down(uuid, nmcli=None):
    return _exec_cmd(build_connection_down_cmd(uuid, nmcli=nmcli))


def connection_delete(uuid, nmcli=None):
    return _exec_cmd(build_connection_delete_cmd(uuid, nmcli=nmcli))


def set_autoconnect(uuid, enabled, nmcli=None):
    return _exec_cmd(build_connection_autoconnect_cmd(uuid, enabled, nmcli=nmcli))


def rename_connection(uuid, name, nmcli=None):
    return _exec_cmd(build_connection_rename_cmd(uuid, name, nmcli=nmcli))


def signal_icon(signal):
    if signal >= 80:
        return "󰤨"
    if signal >= 60:
        return "󰤥"
    if signal >= 40:
        return "󰤢"
    if signal >= 20:
        return "󰤟"
    return "󰤯"


def friendly_type(conn_type):
    if conn_type in WIFI_TYPES:
        return "Wi-Fi"
    if conn_type in ETHERNET_TYPES:
        return "Wired"
    if conn_type == "wireguard":
        return "WireGuard"
    if conn_type == "vpn" or conn_type.startswith("vpn"):
        return "VPN"
    return conn_type or "Network"


# --------------------------------------------------------------------------- GTK3 UI
EXTRA_CSS = """
.nm-section-title {{
  color: {primary};
  font-weight: bold;
  font-size: 11.5pt;
  margin-top: 6px;
}}
.nm-muted {{
  color: {muted};
  font-size: 9.5pt;
}}
.nm-detail {{
  color: {text};
  font-size: 9.5pt;
}}
.nm-pill-muted {{
  background-color: {surface};
  color: {muted};
  border: 1px solid alpha({primary}, 0.25);
  border-radius: 7px;
  padding: 2px 8px;
  font-size: 9pt;
}}
.demiarch-settings button.nm-danger {{
  border-color: alpha({urgent}, 0.45);
  color: {urgent};
}}
.demiarch-settings button.nm-danger:hover {{
  background-color: alpha({urgent}, 0.16);
  border-color: {urgent};
}}
.demiarch-settings entry {{
  background-color: {surface};
  color: {text};
  border: 1px solid alpha({primary}, 0.40);
  border-radius: 7px;
  padding: 6px 10px;
}}
.demiarch-settings entry:focus {{
  border-color: {primary};
}}
.demiarch-settings checkbutton {{
  color: {text};
}}
"""


def run_gui(anchor=None):
    try:
        import demiarch_gtk as dg
        from gi.repository import Gdk, GLib, Gtk
    except (ImportError, ValueError):
        print("network-manager: GTK3 (python-gobject, gtk3) is not available", file=sys.stderr)
        return 1

    dg.init(dg.PANEL_CLASS if anchor else dg.APP_CLASS)
    dg.add_extra_css(EXTRA_CSS.format(**dg.palette()))

    app = NetworkManagerWindow(dg, Gtk, Gdk, GLib, anchor=anchor)
    app.show_all()
    Gtk.main()
    return 0


class NetworkManagerWindow:
    def __init__(self, dg, Gtk, Gdk, GLib, anchor=None, host=None):
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.busy = False
        self.state = None
        self._suppress_wifi_signal = False
        self.closed = False

        if host is not None:
            # host: an EmbeddedSettingsPage of the combined Settings window (#661).
            self.win = host
            dg.add_extra_css(EXTRA_CSS.format(**dg.palette()))
        elif anchor:
            self.win = dg.open_settings_window(
                "Network Manager", 460, 640, subtitle="Loading…",
                anchor=anchor, app_id="network-manager",
            )
        else:
            self.win = dg.SettingsWindow("Network Manager", 860, 680, subtitle="Loading…")
        self.refresh_btn = self.win.add_header_button("Refresh", self.on_refresh, at_start=True)

        self.rescan_btn = Gtk.Button(label="Rescan")
        self.rescan_btn.connect("clicked", self.on_rescan)
        self.win.header.pack_end(self.rescan_btn)

        wifi_hdr, self.wifi_switch = dg.header_switch("Wi-Fi", self.on_wifi_switch,
                                                     label_class="nm-muted")
        self.wifi_hdr = wifi_hdr
        self.win.header.pack_end(wifi_hdr)

        self.scroll, self.body = dg.scrolled_card_list(self.win, margin_bottom=8)

        self.win.connect("destroy", self._on_destroy)
        self.win.set_status("Loading network status…")
        self.refresh(rescan=False)

    def _on_destroy(self, *_args):
        # A scan or refresh still running finishes in the background; its result is dropped.
        self.closed = True

    def show_all(self):
        self.win.show_all()

    # ------------------------------------------------------------------ background runner
    def _run_async(self, status_msg, work, on_done):
        if self.busy:
            return
        self.busy = True
        self.refresh_btn.set_sensitive(False)
        self.rescan_btn.set_sensitive(False)
        self.wifi_switch.set_sensitive(False)
        if status_msg:
            self.win.set_status(status_msg)

        def runner():
            result = work()
            self.GLib.idle_add(self._finish_async, result, on_done)

        threading.Thread(target=runner, daemon=True).start()

    def _finish_async(self, result, on_done):
        if self.closed:
            return False
        self.busy = False
        self.refresh_btn.set_sensitive(True)
        self.rescan_btn.set_sensitive(True)
        self.wifi_switch.set_sensitive(True)
        on_done(result)
        mark = getattr(self.win, 'mark_content_ready', None)
        if callable(mark):
            mark()
        return False

    def refresh(self, rescan=False, status_after=None, error_after=False):
        msg = "Scanning for Wi-Fi networks…" if rescan else "Refreshing network status…"

        def work():
            return collect_state(rescan=rescan)

        def done(state):
            self.state = state
            self.render(state)
            if status_after:
                self.win.set_status(status_after, error=error_after)
            elif not state["nm_available"]:
                self.win.set_status(state["error"] or "NetworkManager unavailable", error=True)
            else:
                self.win.set_status(self._summary_status(state))

        self._run_async(msg, work, done)

    def _summary_status(self, state):
        active = state["active_connections"]
        if not active:
            return "Offline · no active connections"
        parts = []
        for conn in active:
            ip = conn["ipv4"][0].split("/")[0] if conn["ipv4"] else ""
            label = f"{friendly_type(conn['type'])}: {conn['connection']}"
            if ip:
                label += f" ({ip})"
            parts.append(label)
        return " · ".join(parts)

    def _header_subtitle(self, state):
        if not state["nm_available"]:
            return "NetworkManager unavailable"
        active = state["active_connections"]
        if not active:
            return "Offline"
        first = active[0]
        ip = first["ipv4"][0].split("/")[0] if first["ipv4"] else ""
        base = f"{friendly_type(first['type'])} · {first['connection']}"
        return f"{base} · {ip}" if ip else base

    # ------------------------------------------------------------------ rendering
    def render(self, state):
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.body)):
            for child in list(self.body.get_children()):
                self.body.remove(child)

            self.win.header.set_subtitle(self._header_subtitle(state))

            self._suppress_wifi_signal = True
            self.wifi_switch.set_active(bool(state["wifi_enabled"]))
            self._suppress_wifi_signal = False
            self.wifi_hdr.set_visible(bool(state["has_wifi"]))
            self.rescan_btn.set_visible(bool(state["has_wifi"] and state["wifi_enabled"]))

            if not state["nm_available"]:
                card = self._empty_card(
                    state["error"] or "NetworkManager is not running.",
                    button_label="Retry",
                    callback=self.on_refresh,
                )
                self.body.pack_start(card, False, False, 0)
                self.body.show_all()
                return

            # 1. Active Connections
            self._add_section_header("Active Connections")
            if not state["active_connections"]:
                self.body.pack_start(self._empty_card("No active network connections."), False, False, 0)
            else:
                for conn in state["active_connections"]:
                    self.body.pack_start(self._active_card(conn), False, False, 0)

            # 2. Wi-Fi Networks
            self._add_section_header("Wi-Fi Networks")
            if not state["has_wifi"]:
                self.body.pack_start(
                    self._empty_card("No Wi-Fi hardware detected on this machine."),
                    False, False, 0,
                )
            elif not state["wifi_enabled"]:
                self.body.pack_start(
                    self._empty_card(
                        "Wi-Fi radio is turned off.",
                        button_label="Turn Wi-Fi On",
                        callback=lambda _b: self._toggle_wifi(True),
                    ),
                    False, False, 0,
                )
            elif not state["wifi_networks"]:
                self.body.pack_start(
                    self._empty_card(
                        "No Wi-Fi networks found nearby.",
                        button_label="Rescan",
                        callback=self.on_rescan,
                    ),
                    False, False, 0,
                )
            else:
                for net in state["wifi_networks"]:
                    self.body.pack_start(self._wifi_card(net), False, False, 0)

            # 3. VPN Connections
            self._add_section_header("VPN Connections")
            if not state["vpn_profiles"]:
                self.body.pack_start(
                    self._empty_card("No VPN profiles configured in NetworkManager."),
                    False, False, 0,
                )
            else:
                for vpn in state["vpn_profiles"]:
                    self.body.pack_start(self._vpn_card(vpn), False, False, 0)

            # 4. Saved Profiles
            self._add_section_header("Saved Profiles")
            if not state["saved_profiles"]:
                self.body.pack_start(self._empty_card("No saved network profiles."), False, False, 0)
            else:
                for prof in state["saved_profiles"]:
                    self.body.pack_start(self._saved_profile_card(prof), False, False, 0)

            self.body.show_all()

    def _add_section_header(self, title):
        self.dg.add_section_title(self.body, title)

    def _empty_card(self, message, button_label=None, callback=None):
        Gtk = self.Gtk
        card = Gtk.Box(spacing=10)
        self.dg.style(card, "demiarch-card")
        lbl = Gtk.Label(label=message, xalign=0)
        lbl.set_line_wrap(True)
        self.dg.style(lbl, "nm-muted")
        card.pack_start(lbl, True, True, 0)
        if button_label and callback:
            btn = Gtk.Button(label=button_label)
            self.dg.style(btn, "suggested-action")
            btn.connect("clicked", callback)
            card.pack_end(btn, False, False, 0)
        return card

    def _active_card(self, conn):
        Gtk = self.Gtk
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card", "active")

        top = Gtk.Box(spacing=8)
        title = Gtk.Label(label=conn["connection"], xalign=0)
        title.set_ellipsize(3)
        self.dg.style(title, "name")
        top.pack_start(title, True, True, 0)

        kind_badge = Gtk.Label(label=friendly_type(conn["type"]))
        self.dg.style(kind_badge, "demiarch-badge")
        top.pack_start(kind_badge, False, False, 0)

        iface_badge = Gtk.Label(label=conn["device"])
        self.dg.style(iface_badge, "nm-pill-muted")
        top.pack_start(iface_badge, False, False, 0)

        disc_btn = Gtk.Button(label="Disconnect")
        disc_btn.connect("clicked", lambda _b, c=conn: self.on_disconnect_active(c))
        top.pack_end(disc_btn, False, False, 0)
        card.pack_start(top, False, False, 0)

        details = []
        if conn["ipv4"]:
            details.append(f"IPv4: {', '.join(conn['ipv4'])}")
        if conn["gateway4"]:
            details.append(f"Gateway: {conn['gateway4']}")
        if conn["dns4"]:
            details.append(f"DNS: {', '.join(conn['dns4'])}")
        if conn["ipv6"]:
            details.append(f"IPv6: {conn['ipv6'][0]}")
        if conn["speed"]:
            details.append(f"Link: {conn['speed']}")
        if conn["signal"] is not None:
            details.append(f"Signal: {conn['signal']}%")

        if details:
            info_lbl = Gtk.Label(label="  ·  ".join(details), xalign=0)
            info_lbl.set_line_wrap(True)
            # Pango.WrapMode.WORD_CHAR (2) so long IPv6/DNS values wrap inside a 460px popup.
            info_lbl.set_line_wrap_mode(2)
            info_lbl.set_max_width_chars(48)
            info_lbl.set_selectable(True)
            self.dg.style(info_lbl, "nm-detail")
            card.pack_start(info_lbl, False, False, 0)

        return card

    def _wifi_card(self, net):
        Gtk = self.Gtk
        card = Gtk.Box(spacing=10)
        self.dg.style(card, "demiarch-card", *(["active"] if net["in_use"] else []))

        sig_lbl = Gtk.Label(label=f"{signal_icon(net['signal'])} {net['signal']}%")
        sig_lbl.set_width_chars(6)
        self.dg.style(sig_lbl, "nm-detail")
        card.pack_start(sig_lbl, False, False, 0)

        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name_row = Gtk.Box(spacing=6)
        name_lbl = Gtk.Label(label=net["display_name"], xalign=0)
        name_lbl.set_ellipsize(3)
        self.dg.style(name_lbl, "name")
        name_row.pack_start(name_lbl, False, False, 0)

        if net["in_use"]:
            badge = Gtk.Label(label="Connected")
            self.dg.style(badge, "demiarch-badge")
            name_row.pack_start(badge, False, False, 0)
        elif net["saved"]:
            badge = Gtk.Label(label="Saved")
            self.dg.style(badge, "nm-pill-muted")
            name_row.pack_start(badge, False, False, 0)

        info_box.pack_start(name_row, False, False, 0)

        sec_text = f"󰌾 {net['security']}" if net["secured"] else "Open"
        meta = f"{sec_text} · {net['freq']}" if net["freq"] else sec_text
        meta_lbl = Gtk.Label(label=meta, xalign=0)
        self.dg.style(meta_lbl, "nm-muted")
        info_box.pack_start(meta_lbl, False, False, 0)
        card.pack_start(info_box, True, True, 0)

        if net["in_use"]:
            btn = Gtk.Button(label="Disconnect")
            btn.connect("clicked", lambda _b, n=net: self.on_wifi_disconnect(n))
            card.pack_end(btn, False, False, 0)
        else:
            btn = Gtk.Button(label="Connect")
            self.dg.style(btn, "suggested-action")
            btn.connect("clicked", lambda _b, n=net: self.on_wifi_connect(n))
            card.pack_end(btn, False, False, 0)

        if net["saved"]:
            prof = self._find_profile_by_name(net["ssid"])
            if prof:
                forget_btn = Gtk.Button(label="Forget")
                self.dg.style(forget_btn, "nm-danger")
                forget_btn.connect("clicked", lambda _b, p=prof: self.on_forget_profile(p))
                card.pack_end(forget_btn, False, False, 0)

        return card

    def _vpn_card(self, vpn):
        Gtk = self.Gtk
        card = Gtk.Box(spacing=10)
        self.dg.style(card, "demiarch-card", *(["active"] if vpn["active"] else []))

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name_row = Gtk.Box(spacing=6)
        name_lbl = Gtk.Label(label=vpn["name"], xalign=0)
        name_lbl.set_ellipsize(3)
        self.dg.style(name_lbl, "name")
        name_row.pack_start(name_lbl, False, False, 0)

        type_badge = Gtk.Label(label=friendly_type(vpn["type"]))
        self.dg.style(type_badge, "nm-pill-muted")
        name_row.pack_start(type_badge, False, False, 0)

        if vpn["active"]:
            active_badge = Gtk.Label(label="Connected")
            self.dg.style(active_badge, "demiarch-badge")
            name_row.pack_start(active_badge, False, False, 0)

        info.pack_start(name_row, False, False, 0)
        if vpn["device"]:
            sub = Gtk.Label(label=f"Interface: {vpn['device']}", xalign=0)
            self.dg.style(sub, "nm-muted")
            info.pack_start(sub, False, False, 0)
        card.pack_start(info, True, True, 0)

        btn = Gtk.Button(label="Disconnect" if vpn["active"] else "Connect")
        if not vpn["active"]:
            self.dg.style(btn, "suggested-action")
        btn.connect("clicked", lambda _b, p=vpn: self.on_toggle_profile(p))
        card.pack_end(btn, False, False, 0)
        return card

    def _saved_profile_card(self, prof):
        Gtk = self.Gtk
        # Two-row card so Saved Profiles stay within the 460px corner popup width
        # instead of stretching the window to ~1000px on wide fonts.
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card", *(["active"] if prof["active"] else []))

        row = Gtk.Box(spacing=6)
        name_lbl = Gtk.Label(label=prof["name"], xalign=0)
        name_lbl.set_ellipsize(3)
        self.dg.style(name_lbl, "name")
        row.pack_start(name_lbl, True, True, 0)

        kind = Gtk.Label(label=friendly_type(prof["type"]))
        self.dg.style(kind, "nm-pill-muted")
        row.pack_start(kind, False, False, 0)

        if prof["active"]:
            act = Gtk.Label(label="Active")
            self.dg.style(act, "demiarch-badge")
            row.pack_start(act, False, False, 0)
        card.pack_start(row, False, False, 0)

        actions = Gtk.Box(spacing=6)
        auto_box = Gtk.Box(spacing=6)
        auto_lbl = Gtk.Label(label="Autoconnect")
        self.dg.style(auto_lbl, "nm-muted")
        auto_sw = Gtk.Switch()
        auto_sw.set_active(bool(prof["autoconnect"]))
        auto_sw.set_valign(Gtk.Align.CENTER)
        auto_sw.connect("state-set", self.on_autoconnect_toggle, prof)
        auto_box.pack_start(auto_lbl, False, False, 0)
        auto_box.pack_start(auto_sw, False, False, 0)
        actions.pack_start(auto_box, False, False, 0)

        forget_btn = Gtk.Button(label="Forget")
        self.dg.style(forget_btn, "nm-danger")
        forget_btn.connect("clicked", lambda _b, p=prof: self.on_forget_profile(p))
        actions.pack_end(forget_btn, False, False, 0)

        edit_btn = Gtk.Button(label="Edit")
        edit_btn.demiarch_row_id = "network-profile-edit"  # Settings window Advanced (#661)
        edit_btn.connect("clicked", lambda _b, p=prof: self.on_edit_profile(p))
        actions.pack_end(edit_btn, False, False, 0)

        act_btn = Gtk.Button(label="Disconnect" if prof["active"] else "Connect")
        if not prof["active"]:
            self.dg.style(act_btn, "suggested-action")
        act_btn.connect("clicked", lambda _b, p=prof: self.on_toggle_profile(p))
        actions.pack_end(act_btn, False, False, 0)
        card.pack_start(actions, False, False, 0)
        return card

    def _find_profile_by_name(self, name):
        if not self.state:
            return None
        for prof in self.state.get("saved_profiles", []):
            if prof["name"] == name:
                return prof
        return None

    # ------------------------------------------------------------------ password dialog
    def _hold_open(self, hold):
        if hasattr(self.win, "set_hold_open"):
            self.win.set_hold_open(hold)

    def _prompt_wifi_password(self, net, error_hint=None):
        Gtk = self.Gtk
        self._hold_open(True)
        dialog = Gtk.Dialog(
            title=f"Connect to {net['display_name']}",
            transient_for=getattr(self.win, "window", self.win),
            modal=True,
        )
        self.dg.style(dialog, "demiarch-settings")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        connect_btn = dialog.add_button("Connect", Gtk.ResponseType.OK)
        self.dg.style(connect_btn, "suggested-action")
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.set_default_size(400, -1)

        box = dialog.get_content_area()
        box.set_spacing(10)
        box.set_border_width(14)

        ssid_entry = None
        if net["hidden"]:
            ssid_lbl = Gtk.Label(label="Network name (SSID):", xalign=0)
            box.pack_start(ssid_lbl, False, False, 0)
            ssid_entry = Gtk.Entry()
            ssid_entry.set_placeholder_text("Enter hidden SSID")
            box.pack_start(ssid_entry, False, False, 0)

        prompt_text = f"Enter password for {net['display_name']}"
        if net["security"]:
            prompt_text += f" ({net['security']})"
        lbl = Gtk.Label(label=prompt_text, xalign=0)
        lbl.set_line_wrap(True)
        box.pack_start(lbl, False, False, 0)

        if error_hint:
            err_lbl = Gtk.Label(label=error_hint, xalign=0)
            err_lbl.set_line_wrap(True)
            self.dg.style(err_lbl, "demiarch-status", "error")
            box.pack_start(err_lbl, False, False, 0)

        pw_entry = Gtk.Entry()
        pw_entry.set_visibility(False)
        pw_entry.set_activates_default(True)
        pw_entry.set_placeholder_text("Password")
        box.pack_start(pw_entry, False, False, 0)

        show_cb = Gtk.CheckButton(label="Show password")
        show_cb.connect("toggled", lambda cb: pw_entry.set_visibility(cb.get_active()))
        box.pack_start(show_cb, False, False, 0)

        dialog.show_all()
        if ssid_entry is not None:
            ssid_entry.grab_focus()
        else:
            pw_entry.grab_focus()

        resp = dialog.run()
        ssid = ssid_entry.get_text().strip() if ssid_entry is not None else net["ssid"]
        password = pw_entry.get_text()
        dialog.destroy()
        self._hold_open(False)

        if resp != Gtk.ResponseType.OK:
            return None, None
        return ssid, password

    def _prompt_edit_profile(self, prof):
        Gtk = self.Gtk
        self._hold_open(True)
        dialog = Gtk.Dialog(
            title=f"Edit {prof['name']}",
            transient_for=getattr(self.win, "window", self.win),
            modal=True,
        )
        self.dg.style(dialog, "demiarch-settings")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        save_btn = dialog.add_button("Save", Gtk.ResponseType.OK)
        self.dg.style(save_btn, "suggested-action")
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.set_default_size(400, -1)

        box = dialog.get_content_area()
        box.set_spacing(10)
        box.set_border_width(14)
        lbl = Gtk.Label(label="Connection name:", xalign=0)
        box.pack_start(lbl, False, False, 0)
        entry = Gtk.Entry()
        entry.set_text(prof["name"])
        entry.set_activates_default(True)
        box.pack_start(entry, False, False, 0)
        dialog.show_all()
        entry.grab_focus()
        resp = dialog.run()
        name = entry.get_text().strip()
        dialog.destroy()
        self._hold_open(False)
        if resp != Gtk.ResponseType.OK:
            return None
        return name

    def _confirm_forget(self, name):
        Gtk = self.Gtk
        # The modal confirmation takes focus from the corner panel. Without hold-open,
        # CornerPanelWindow closes on focus-out after 120 ms and takes this dialog with it.
        self._hold_open(True)
        dialog = Gtk.Dialog(
            title=f"Forget {name}?",
            transient_for=getattr(self.win, "window", self.win),
            modal=True,
        )
        self.dg.style(dialog, "demiarch-settings")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        forget_btn = dialog.add_button("Forget", Gtk.ResponseType.OK)
        self.dg.style(forget_btn, "nm-danger")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        box = dialog.get_content_area()
        box.set_border_width(14)
        lbl = Gtk.Label(
            label=f"Remove saved network profile \"{name}\" and any stored credentials?",
            xalign=0,
        )
        lbl.set_line_wrap(True)
        box.pack_start(lbl, False, False, 0)
        dialog.show_all()
        try:
            resp = dialog.run()
        finally:
            dialog.destroy()
            self._hold_open(False)
        return resp == Gtk.ResponseType.OK

    # ------------------------------------------------------------------ UI callbacks
    def on_refresh(self, _btn=None):
        self.refresh(rescan=False)

    def on_rescan(self, _btn=None):
        def work():
            res = rescan_wifi()
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if not res["ok"]:
                self.win.set_status(res["error"], error=True)
            else:
                self.win.set_status(f"Found {len(state['wifi_networks'])} Wi-Fi networks")

        self._run_async("Scanning for Wi-Fi networks…", work, done)

    def on_wifi_switch(self, _switch, active):
        if self._suppress_wifi_signal:
            return False
        self._toggle_wifi(active)
        return True

    def _toggle_wifi(self, enabled):
        def work():
            res = set_wifi_radio(enabled)
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if not res["ok"]:
                self.win.set_status(res["error"], error=True)
            else:
                self.win.set_status("Wi-Fi turned on" if enabled else "Wi-Fi turned off")

        label = "Turning Wi-Fi on…" if enabled else "Turning Wi-Fi off…"
        self._run_async(label, work, done)

    def on_wifi_connect(self, net, error_hint=None):
        if net["saved"] and not error_hint:
            prof = self._find_profile_by_name(net["ssid"])
            if prof:
                self._connect_saved_wifi(net, prof)
                return

        ssid = net["ssid"]
        password = None
        if net["secured"] or net["hidden"] or error_hint:
            ssid, password = self._prompt_wifi_password(net, error_hint=error_hint)
            if ssid is None:
                return
            if not ssid:
                self.win.set_status("Enter a network name to connect.", error=True)
                return

        def work():
            res = connect_wifi(ssid, password=password, hidden=net["hidden"],
                               security=net.get("security"))
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                self.win.set_status(f"Connected to {ssid}")
            elif res["needs_password"] and net["secured"]:
                self.win.set_status(f"Authentication failed for {ssid}", error=True)
                self.on_wifi_connect(net, error_hint="Authentication failed. Check the password and try again.")
            else:
                self.win.set_status(res["error"], error=True)

        self._run_async(f"Connecting to {ssid}…", work, done)

    def _connect_saved_wifi(self, net, prof):
        def work():
            res = connection_up(prof["uuid"])
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                self.win.set_status(f"Connected to {prof['name']}")
            elif res["needs_password"]:
                self.on_wifi_connect(net, error_hint="Password required or expired.")
            else:
                self.win.set_status(res["error"], error=True)

        self._run_async(f"Connecting to {prof['name']}…", work, done)

    def on_wifi_disconnect(self, net):
        prof = self._find_profile_by_name(net["ssid"])
        if prof:
            self.on_toggle_profile(prof)
            return
        active_wifi = next(
            (c for c in (self.state or {}).get("active_connections", []) if c["type"] == "wifi"),
            None,
        )
        if active_wifi:
            self.on_disconnect_active(active_wifi)

    def on_disconnect_active(self, conn):
        def work():
            res = connection_down(conn["uuid"]) if conn.get("uuid") else disconnect_device(conn["device"])
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                self.win.set_status(f"Disconnected {conn['connection']}")
            else:
                self.win.set_status(res["error"], error=True)

        self._run_async(f"Disconnecting {conn['connection']}…", work, done)

    def on_toggle_profile(self, prof):
        going_down = prof["active"]

        def work():
            res = connection_down(prof["uuid"]) if going_down else connection_up(prof["uuid"])
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                verb = "Disconnected" if going_down else "Connected"
                self.win.set_status(f"{verb} {prof['name']}")
            else:
                self.win.set_status(res["error"], error=True)

        verb = "Disconnecting" if going_down else "Connecting"
        self._run_async(f"{verb} {prof['name']}…", work, done)

    def on_autoconnect_toggle(self, _switch, active, prof):
        def work():
            res = set_autoconnect(prof["uuid"], active)
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                word = "enabled" if active else "disabled"
                self.win.set_status(f"Autoconnect {word} for {prof['name']}")
            else:
                self.win.set_status(res["error"], error=True)

        self._run_async(f"Updating autoconnect for {prof['name']}…", work, done)
        return True

    def on_edit_profile(self, prof):
        name = self._prompt_edit_profile(prof)
        if name is None:
            return
        if not name:
            self.win.set_status("Enter a connection name.", error=True)
            return
        if name == prof["name"]:
            return

        def work():
            res = rename_connection(prof["uuid"], name)
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                self.win.set_status(f"Renamed to {name}")
            else:
                self.win.set_status(res["error"], error=True)

        self._run_async(f"Saving {prof['name']}…", work, done)

    def on_forget_profile(self, prof):
        if not self._confirm_forget(prof["name"]):
            return

        def work():
            res = connection_delete(prof["uuid"])
            state = collect_state(rescan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                self.win.set_status(f"Forgot {prof['name']}")
            else:
                self.win.set_status(res["error"], error=True)

        self._run_async(f"Forgetting {prof['name']}…", work, done)


def _take_anchor(argv):
    rest, anchor = [], None
    args = list(argv)
    i = 0
    while i < len(args):
        item = args[i]
        if item == "--anchor" and i + 1 < len(args):
            anchor = args[i + 1]
            i += 2
            continue
        if item.startswith("--anchor="):
            anchor = item.split("=", 1)[1]
            i += 1
            continue
        rest.append(item)
        i += 1
    if anchor in (None, "", "center"):
        return None, rest
    return anchor, rest


def main(argv):
    anchor, rest = _take_anchor(argv)
    if "--dump" in rest:
        rescan = "--rescan" in rest
        print(json.dumps(collect_state(rescan=rescan), indent=2))
        return 0
    return run_gui(anchor=anchor)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
