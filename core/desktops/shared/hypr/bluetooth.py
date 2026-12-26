#!/usr/bin/env python3
"""Native GTK3 Bluetooth settings for demiArch (demiArch #122).

Replaces bluetui. Uses the shared demiArch GTK3 helper for the floating window, or a
southeast corner panel when opened from the bar with --anchor southeast. Pairing that
asks for a PIN keeps the panel open until the user finishes or cancels.

  bluetooth.py                     open the GTK3 Bluetooth window
  bluetooth.py --anchor southeast  open the bar corner panel
  bluetooth.py --dump              print adapter and device state as JSON (tests, headless)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

CTL_TIMEOUT = 12
SCAN_SECONDS = 8
DEVICE_RE = re.compile(r"^Device\s+([0-9A-Fa-f:]{17})\s+(.*)$")


def bluetoothctl_binary(ctl=None):
    return ctl or os.environ.get("BLUETOOTHCTL_BIN") or shutil.which("bluetoothctl") or "bluetoothctl"


def run_ctl(args, ctl=None, timeout=CTL_TIMEOUT, input_text=None):
    cmd = [bluetoothctl_binary(ctl), *args]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False, input=input_text
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "bluetoothctl is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "bluetoothctl timed out"
    except OSError as exc:
        return 1, "", str(exc)


def parse_show(output):
    info = {
        "available": False,
        "powered": False,
        "discoverable": False,
        "pairable": False,
        "discovering": False,
        "name": "",
        "address": "",
        "error": None,
    }
    if not output.strip():
        info["error"] = "No Bluetooth adapter found"
        return info
    info["available"] = True
    for raw in output.splitlines():
        line = raw.strip()
        if line.startswith("Controller "):
            parts = line.split()
            if len(parts) >= 2:
                info["address"] = parts[1]
        elif line.startswith("Name:"):
            info["name"] = line.split(":", 1)[1].strip()
        elif line.startswith("Powered:"):
            info["powered"] = line.split(":", 1)[1].strip().lower() == "yes"
        elif line.startswith("Discoverable:"):
            info["discoverable"] = line.split(":", 1)[1].strip().lower() == "yes"
        elif line.startswith("Pairable:"):
            info["pairable"] = line.split(":", 1)[1].strip().lower() == "yes"
        elif line.startswith("Discovering:"):
            info["discovering"] = line.split(":", 1)[1].strip().lower() == "yes"
    return info


def parse_devices(output, paired=None, connected=None):
    paired = set(paired or ())
    connected = set(connected or ())
    devices = []
    seen = set()
    for raw in output.splitlines():
        match = DEVICE_RE.match(raw.strip())
        if not match:
            continue
        address, name = match.group(1).upper(), match.group(2).strip() or match.group(1)
        if address in seen:
            continue
        seen.add(address)
        devices.append({
            "address": address,
            "name": name,
            "paired": address in paired,
            "connected": address in connected,
        })
    devices.sort(key=lambda d: (not d["connected"], not d["paired"], d["name"].lower()))
    return devices


def _device_set(output):
    found = set()
    for raw in output.splitlines():
        match = DEVICE_RE.match(raw.strip())
        if match:
            found.add(match.group(1).upper())
    return found


def collect_state(ctl=None, scan=False):
    rc, out, err = run_ctl(["show"], ctl=ctl)
    if rc == 127:
        return {
            "available": False,
            "error": "bluetoothctl is not installed. Install bluez-utils to manage Bluetooth.",
            "adapter": parse_show(""),
            "devices": [],
        }
    adapter = parse_show(out if rc == 0 else "")
    if not adapter["available"]:
        adapter["error"] = (err or out or "No Bluetooth adapter found").strip().splitlines()[0]
        return {"available": False, "error": adapter["error"], "adapter": adapter, "devices": []}

    if scan and adapter["powered"]:
        run_ctl(["--timeout", str(SCAN_SECONDS), "scan", "on"], ctl=ctl, timeout=SCAN_SECONDS + 4)

    _, devices_out, _ = run_ctl(["devices"], ctl=ctl)
    _, paired_out, _ = run_ctl(["devices", "Paired"], ctl=ctl)
    _, connected_out, _ = run_ctl(["devices", "Connected"], ctl=ctl)
    devices = parse_devices(
        devices_out,
        paired=_device_set(paired_out),
        connected=_device_set(connected_out),
    )
    return {"available": True, "error": None, "adapter": adapter, "devices": devices}


def set_powered(enabled, ctl=None):
    rc, _, err = run_ctl(["power", "on" if enabled else "off"], ctl=ctl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not change power")}


def pair_device(address, pin=None, ctl=None):
    if pin:
        # Drive the default agent: pair, then answer the PIN prompt.
        script = f"pair {address}\n{pin}\nquit\n"
        rc, out, err = run_ctl([], ctl=ctl, timeout=30, input_text=script)
    else:
        rc, out, err = run_ctl(["pair", address], ctl=ctl, timeout=30)
    text = (err or out or "").strip()
    needs_pin = any(token in text.lower() for token in ("pin", "passkey", "enter"))
    if rc == 0:
        run_ctl(["trust", address], ctl=ctl)
        return {"ok": True, "error": None, "needs_pin": False}
    return {
        "ok": False,
        "error": text.splitlines()[0] if text else "Pairing failed",
        "needs_pin": needs_pin,
    }


def connect_device(address, ctl=None):
    rc, _, err = run_ctl(["connect", address], ctl=ctl, timeout=20)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not connect")}


def disconnect_device(address, ctl=None):
    rc, _, err = run_ctl(["disconnect", address], ctl=ctl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not disconnect")}


def remove_device(address, ctl=None):
    rc, _, err = run_ctl(["remove", address], ctl=ctl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not forget the device")}


def run_gui(anchor=None):
    try:
        import demiarch_gtk as dg
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError):
        print("bluetooth: GTK3 (python-gobject, gtk3) is not available", file=sys.stderr)
        return 1

    dg.init(dg.PANEL_CLASS if anchor else dg.APP_CLASS)
    app = BluetoothWindow(dg, Gtk, GLib, anchor=anchor)
    app.show_all()
    Gtk.main()
    return 0


class BluetoothWindow:
    def __init__(self, dg, Gtk, GLib, anchor=None):
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.busy = False
        self.state = None
        self._suppress = False
        if anchor:
            self.win = dg.open_settings_window("Bluetooth", 440, 620, subtitle="Loading…",
                                               anchor=anchor, app_id="bluetooth")
        else:
            self.win = dg.SettingsWindow("Bluetooth", 720, 640, subtitle="Loading…")
        self.win.add_header_button("Scan", self.on_scan, suggested=True, at_start=True)

        power_box = Gtk.Box(spacing=6)
        power_lbl = Gtk.Label(label="Power")
        self.power_switch = Gtk.Switch()
        self.power_switch.set_valign(Gtk.Align.CENTER)
        self.power_switch.connect("state-set", self.on_power)
        power_box.pack_start(power_lbl, False, False, 0)
        power_box.pack_start(self.power_switch, False, False, 0)
        self.win.header.pack_end(power_box)

        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.scroll.add(self.body)
        self.win.content.pack_start(self.scroll, True, True, 0)
        self.refresh(scan=False)

    def show_all(self):
        self.win.show_all()

    def _run_async(self, status_msg, work, on_done):
        if self.busy:
            return
        self.busy = True
        if status_msg:
            self.win.set_status(status_msg)

        def runner():
            result = work()
            self.GLib.idle_add(self._finish_async, result, on_done)

        threading.Thread(target=runner, daemon=True).start()

    def _finish_async(self, result, on_done):
        self.busy = False
        on_done(result)
        return False

    def refresh(self, scan=False, status_after=None, error_after=False):
        def work():
            return collect_state(scan=scan)

        def done(state):
            self.state = state
            self.render(state)
            if status_after:
                self.win.set_status(status_after, error=error_after)
            elif not state["available"]:
                self.win.set_status(state["error"] or "Bluetooth unavailable", error=True)
            else:
                adapter = state["adapter"]
                power = "On" if adapter["powered"] else "Off"
                self.win.set_status(f"{adapter['name'] or 'Adapter'} · {power}")
                self.win.header.set_subtitle(adapter["name"] or adapter["address"] or "Bluetooth")

        self._run_async("Scanning for devices…" if scan else "Refreshing Bluetooth…", work, done)

    def render(self, state):
        for child in list(self.body.get_children()):
            self.body.remove(child)
        adapter = state["adapter"]
        self._suppress = True
        self.power_switch.set_active(bool(adapter.get("powered")))
        self._suppress = False

        if not state["available"]:
            self.body.pack_start(self._empty(state["error"] or "Bluetooth is not available."),
                                 False, False, 0)
            self.body.show_all()
            return

        if not adapter["powered"]:
            self.body.pack_start(self._empty("Bluetooth is turned off.", "Turn On",
                                             lambda _b: self._set_power(True)), False, False, 0)
            self.body.show_all()
            return

        connected = [d for d in state["devices"] if d["connected"]]
        paired = [d for d in state["devices"] if d["paired"] and not d["connected"]]
        nearby = [d for d in state["devices"] if not d["paired"]]

        self._section("Connected")
        if not connected:
            self.body.pack_start(self._empty("No devices connected."), False, False, 0)
        else:
            for dev in connected:
                self.body.pack_start(self._device_card(dev), False, False, 0)

        self._section("Paired")
        if not paired:
            self.body.pack_start(self._empty("No paired devices."), False, False, 0)
        else:
            for dev in paired:
                self.body.pack_start(self._device_card(dev), False, False, 0)

        self._section("Nearby")
        if not nearby:
            self.body.pack_start(self._empty("No nearby devices yet. Scan to look again.",
                                             "Scan", self.on_scan), False, False, 0)
        else:
            for dev in nearby:
                self.body.pack_start(self._device_card(dev), False, False, 0)
        self.body.show_all()

    def _section(self, title):
        lbl = self.Gtk.Label(label=title, xalign=0)
        self.body.pack_start(lbl, False, False, 0)

    def _empty(self, message, button_label=None, callback=None):
        Gtk = self.Gtk
        card = Gtk.Box(spacing=10)
        self.dg.style(card, "demiarch-card")
        lbl = Gtk.Label(label=message, xalign=0)
        lbl.set_line_wrap(True)
        card.pack_start(lbl, True, True, 0)
        if button_label and callback:
            btn = Gtk.Button(label=button_label)
            self.dg.style(btn, "suggested-action")
            btn.connect("clicked", callback)
            card.pack_end(btn, False, False, 0)
        return card

    def _device_card(self, dev):
        Gtk = self.Gtk
        card = Gtk.Box(spacing=10)
        self.dg.style(card, "demiarch-card", *(["active"] if dev["connected"] else []))
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name = Gtk.Label(label=dev["name"], xalign=0)
        name.set_ellipsize(3)
        self.dg.style(name, "name")
        addr = Gtk.Label(label=dev["address"], xalign=0)
        info.pack_start(name, False, False, 0)
        info.pack_start(addr, False, False, 0)
        card.pack_start(info, True, True, 0)

        if dev["connected"]:
            btn = Gtk.Button(label="Disconnect")
            btn.connect("clicked", lambda _b, d=dev: self.on_disconnect(d))
        elif dev["paired"]:
            btn = Gtk.Button(label="Connect")
            self.dg.style(btn, "suggested-action")
            btn.connect("clicked", lambda _b, d=dev: self.on_connect(d))
        else:
            btn = Gtk.Button(label="Pair")
            self.dg.style(btn, "suggested-action")
            btn.connect("clicked", lambda _b, d=dev: self.on_pair(d))
        card.pack_end(btn, False, False, 0)

        if dev["paired"]:
            forget = Gtk.Button(label="Forget")
            forget.connect("clicked", lambda _b, d=dev: self.on_forget(d))
            card.pack_end(forget, False, False, 0)
        return card

    def _hold(self, hold):
        if hasattr(self.win, "set_hold_open"):
            self.win.set_hold_open(hold)

    def _prompt_pin(self, dev, hint=None):
        Gtk = self.Gtk
        self._hold(True)
        dialog = Gtk.Dialog(title=f"Pair {dev['name']}", transient_for=self.win, modal=True)
        self.dg.style(dialog, "demiarch-settings")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        pair_btn = dialog.add_button("Pair", Gtk.ResponseType.OK)
        self.dg.style(pair_btn, "suggested-action")
        dialog.set_default_response(Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_spacing(10)
        box.set_border_width(14)
        text = hint or f"Enter the PIN or passkey for {dev['name']}."
        lbl = Gtk.Label(label=text, xalign=0)
        lbl.set_line_wrap(True)
        box.pack_start(lbl, False, False, 0)
        entry = Gtk.Entry()
        entry.set_activates_default(True)
        entry.set_placeholder_text("PIN or passkey")
        box.pack_start(entry, False, False, 0)
        dialog.show_all()
        entry.grab_focus()
        resp = dialog.run()
        pin = entry.get_text().strip()
        dialog.destroy()
        self._hold(False)
        if resp != Gtk.ResponseType.OK:
            return None
        return pin

    def on_scan(self, _btn=None):
        self.refresh(scan=True)

    def on_power(self, _switch, active):
        if self._suppress:
            return False
        self._set_power(active)
        return True

    def _set_power(self, enabled):
        def work():
            res = set_powered(enabled)
            state = collect_state(scan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if not res["ok"]:
                self.win.set_status(res["error"], error=True)
            else:
                self.win.set_status("Bluetooth turned on" if enabled else "Bluetooth turned off")

        self._run_async("Turning Bluetooth on…" if enabled else "Turning Bluetooth off…", work, done)

    def on_pair(self, dev, pin=None):
        def work():
            res = pair_device(dev["address"], pin=pin)
            state = collect_state(scan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            if res["ok"]:
                self.win.set_status(f"Paired {dev['name']}")
            elif res.get("needs_pin") and pin is None:
                entered = self._prompt_pin(dev, hint=res.get("error"))
                if entered:
                    self.on_pair(dev, pin=entered)
                else:
                    self.win.set_status("Pairing cancelled")
            else:
                self.win.set_status(res["error"], error=True)

        self._run_async(f"Pairing {dev['name']}…", work, done)

    def on_connect(self, dev):
        def work():
            res = connect_device(dev["address"])
            state = collect_state(scan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            self.win.set_status(
                f"Connected {dev['name']}" if res["ok"] else res["error"],
                error=not res["ok"],
            )

        self._run_async(f"Connecting {dev['name']}…", work, done)

    def on_disconnect(self, dev):
        def work():
            res = disconnect_device(dev["address"])
            state = collect_state(scan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            self.win.set_status(
                f"Disconnected {dev['name']}" if res["ok"] else res["error"],
                error=not res["ok"],
            )

        self._run_async(f"Disconnecting {dev['name']}…", work, done)

    def on_forget(self, dev):
        def work():
            res = remove_device(dev["address"])
            state = collect_state(scan=False)
            return res, state

        def done(payload):
            res, state = payload
            self.state = state
            self.render(state)
            self.win.set_status(
                f"Forgot {dev['name']}" if res["ok"] else res["error"],
                error=not res["ok"],
            )

        self._run_async(f"Forgetting {dev['name']}…", work, done)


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
        print(json.dumps(collect_state(scan=False), indent=2))
        return 0
    return run_gui(anchor=anchor)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
