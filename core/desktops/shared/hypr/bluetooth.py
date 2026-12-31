#!/usr/bin/env python3
"""Native GTK3 Bluetooth settings for demiArch (demiArch #122).

Replaces bluetui. Uses the shared demiArch GTK3 helper for the floating window, or a
southeast corner panel when opened from the bar with --anchor southeast. Pairing that
asks for a PIN keeps the panel open until the user finishes or cancels.

  bluetooth.py                     open the GTK3 Bluetooth window
  bluetooth.py --anchor southeast  open the bar corner panel
  bluetooth.py --dump              print adapter and device state as JSON (tests, headless)
"""
import atexit
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

CTL_TIMEOUT = 5
QUERY_TIMEOUT = 3
SCAN_SECONDS = 8
ADAPTER_POLL_MS = 1000
DEVICE_RE = re.compile(r"^Device\s+([0-9A-Fa-f:]{17})\s+(.*)$")


def bluetoothctl_binary(ctl=None):
    return ctl or os.environ.get("BLUETOOTHCTL_BIN") or shutil.which("bluetoothctl") or "bluetoothctl"


KILL_GRACE = 1.0


def _group_alive(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A group holding only unreaped zombies cannot run anything; count it as gone.
    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat", encoding="utf-8") as fh:
                    fields = fh.read().rsplit(")", 1)[1].split()
            except (OSError, IndexError):
                continue
            if int(fields[2]) == pgid and fields[0] != "Z":
                return True
        return False
    except OSError:
        return True


def _exited_unreaped(proc):
    """True if the child has exited, without reaping it, so its pid stays reserved."""
    if proc.returncode is not None:
        return True
    try:
        return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:
        return True


def stop_process_group(proc, grace=KILL_GRACE):
    """Stop a child started with start_new_session=True, including its descendants.

    Sends SIGTERM to the whole group, waits briefly, then SIGKILLs whatever is
    left, and reaps the child. Safe to call when the child already exited.
    """
    pgid = proc.pid
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            break
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            proc.poll()
            if not _group_alive(pgid):
                break
            time.sleep(0.02)
        else:
            continue
        break
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass


_active_ctl = set()
_active_ctl_lock = threading.RLock()
_ctl_context = threading.local()
_bt_corner_signal_window = None
_ctl_exiting = False


def stop_active_ctl(window=None, exiting=False):
    """Stop bluetoothctl process groups, including queries on daemon threads."""
    global _ctl_exiting
    with _active_ctl_lock:
        if exiting:
            _ctl_exiting = True
        if window is not None:
            window.closed = True
        procs = [proc for proc in _active_ctl
                 if window is None or getattr(proc, "_bt_window", None) is window]
    for proc in procs:
        stop_process_group(proc)


atexit.register(lambda: stop_active_ctl(exiting=True))


def _ctl_signal(signum, _frame):
    stop_active_ctl(exiting=True)
    win = _bt_corner_signal_window
    if win is not None and signum == signal.SIGTERM:
        import demiarch_gtk as dg
        dg.handle_corner_popup_signal(win, signum)
        return
    raise SystemExit(128 + signum)


def run_ctl(args, ctl=None, timeout=CTL_TIMEOUT, input_text=None):
    cmd = [bluetoothctl_binary(ctl), *args]
    window = getattr(_ctl_context, "window", None)
    try:
        with _active_ctl_lock:
            if _ctl_exiting or (window is not None and window.closed):
                return 1, "", "Bluetooth panel closed"
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            proc._bt_window = window
            _active_ctl.add(proc)
    except FileNotFoundError:
        return 127, "", "bluetoothctl is not installed"
    except OSError as exc:
        return 1, "", str(exc)
    try:
        out, err = proc.communicate(input=input_text, timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        stop_process_group(proc)
        try:
            proc.communicate(timeout=KILL_GRACE)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        return 124, "", "bluetoothctl timed out"
    except OSError as exc:
        stop_process_group(proc)
        return 1, "", str(exc)
    finally:
        with _active_ctl_lock:
            _active_ctl.discard(proc)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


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


def system_adapters():
    """List kernel Bluetooth adapters without waiting for bluetoothd."""
    path = os.environ.get("DEMIARCH_BLUETOOTH_SYSFS") or "/sys/class/bluetooth"
    try:
        return tuple(sorted(name for name in os.listdir(path)
                            if re.fullmatch(r"hci[0-9]+", name)))
    except OSError:
        return ()


def _no_adapter_state(ctl=None):
    if shutil.which(bluetoothctl_binary(ctl)) is None:
        error = "bluetoothctl is not installed. Install bluez-utils to manage Bluetooth."
    else:
        error = "No Bluetooth adapter found"
    adapter = parse_show("")
    adapter["error"] = error
    return {"available": False, "error": error, "adapter": adapter, "devices": []}


def collect_state(ctl=None, scan=False):
    if not system_adapters():
        return _no_adapter_state(ctl)
    rc, out, err = run_ctl(["show"], ctl=ctl, timeout=QUERY_TIMEOUT)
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
        run_ctl(["--timeout", str(SCAN_SECONDS), "scan", "on"], ctl=ctl, timeout=SCAN_SECONDS + 2)
        if not system_adapters():
            return _no_adapter_state(ctl)

    outputs = []
    for args in (["devices"], ["devices", "Paired"], ["devices", "Connected"]):
        rc, output, err = run_ctl(args, ctl=ctl, timeout=QUERY_TIMEOUT)
        if rc == 124:
            if not system_adapters():
                return _no_adapter_state(ctl)
            return {"available": False, "error": "bluetoothctl timed out",
                    "adapter": parse_show(""), "devices": []}
        outputs.append(output)
    devices_out, paired_out, connected_out = outputs
    devices = parse_devices(
        devices_out,
        paired=_device_set(paired_out),
        connected=_device_set(connected_out),
    )
    return {"available": True, "error": None, "adapter": adapter, "devices": devices}


def set_powered(enabled, ctl=None):
    rc, _, err = run_ctl(["power", "on" if enabled else "off"], ctl=ctl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not change power")}


PAIR_TIMEOUT = 30
PAIR_COMPLETE_TIMEOUT = 5
BOND_SETTLE_TIMEOUT = 2
ADDRESS_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")
ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])|[\x01\x02]")
# The prompts themselves have no newline; these earlier lines do.
PIN_REQUESTS = ("request pin code", "request passkey")
PROMPT_RE = re.compile(
    r"^\[agent\] (?:Enter PIN code:|Enter passkey \(number in 0-999999\):|"
    r"Confirm passkey \d+ \(yes/no\):|Accept pairing \(yes/no\):|"
    r"Authorize service .*? \(yes/no\):) ?"
    r"|^\[[^\n]*?\]> |^\[bluetooth\]# "
    r"|^Confirm passkey \d+ \(auto\)"
    r"|^Accept pairing \(auto\)"
    r"|^Authorize service \S+ \(auto\)"
    r"|^Waiting to connect to bluetoothd\.\.\."
)


def clean_output(output):
    return ANSI_RE.sub("", output or "").replace("\r", "")


def clean_line(line):
    line = clean_output(line).strip()
    while True:
        match = PROMPT_RE.match(line)
        if not match or match.end() == 0:
            return line
        line = line[match.end():].strip()


def _pairing_error(output):
    for raw in clean_output(output).splitlines():
        line = clean_line(raw)
        low = line.lower()
        # Device names in discovery events are not pairing errors.
        if low.startswith(("[new] ", "[chg] ", "[del] ")):
            continue
        for token in ("failed to pair", "no default controller", "not available"):
            if token in low:
                if token == "not available":
                    start = max(low.rfind("device "), low.rfind("controller "))
                    if start > 0:
                        line = line[start:]
                elif token == "failed to pair":
                    line = line[low.find(token):]
                return line
    return ""


def _device_flag(address, name, ctl=None):
    """True only when bluetoothctl info reports the named property as yes."""
    _, out, _ = run_ctl(["info", address], ctl=ctl)
    for raw in clean_output(out).splitlines():
        key, sep, value = raw.strip().partition(":")
        if sep and key.lower() == name:
            return value.strip().lower() == "yes"
    return False


def device_paired(address, ctl=None):
    return _device_flag(address, "paired", ctl=ctl)


def device_bonded(address, ctl=None):
    """True only when bluetoothctl info reports Bonded: yes, i.e. a key is stored."""
    return _device_flag(address, "bonded", ctl=ctl)


def _pair_session(address, pin=None, ctl=None, timeout=PAIR_TIMEOUT):
    """Pair inside an interactive bluetoothctl session that keeps a pairing agent.

    BlueZ 5.88 bluetoothctl registers its agent only in interactive mode
    (client/main.c skips agent_register when NON_INTERACTIVE is set), so the
    one-shot bluetoothctl pair runs without an agent. The session keeps
    stdin open until pairing finishes, because closing stdin ends bluetoothctl
    and drops its agent while bonding is still in progress.
    """
    # "auto" accepts confirmations and still requests a PIN or passkey when needed.
    try:
        proc = subprocess.Popen(
            [bluetoothctl_binary(ctl), "--agent", "auto"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
            start_new_session=True,
        )
    except FileNotFoundError:
        return "bluetoothctl is not installed"
    except OSError as exc:
        return str(exc)

    chunks = []

    def reader():
        try:
            while True:
                chunk = proc.stdout.read(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        except (OSError, ValueError):
            pass

    def output():
        return clean_output(b"".join(chunks).decode("utf-8", errors="replace"))

    def send(command):
        try:
            proc.stdin.write((command + "\n").encode("utf-8"))
            proc.stdin.flush()
        except OSError:
            pass

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    pin_sent = False
    pending_prompt = False
    try:
        # Another registered agent may be the default; make this session's agent
        # the default once it is registered, then start pairing.
        register_deadline = time.monotonic() + 5
        while (
            not _exited_unreaped(proc)
            and time.monotonic() < register_deadline
            and "agent registered" not in output().lower()
        ):
            time.sleep(0.05)
        send("default-agent")
        # With the BlueZ default AlwaysPairable = false, the adapter is only
        # pairable while an agent is the default. Turn pairable on explicitly so
        # the kernel stores the link key (store_hint) and the bond survives.
        send("pairable on")
        pairable_deadline = time.monotonic() + 3
        while not _exited_unreaped(proc) and time.monotonic() < pairable_deadline:
            text = output().lower()
            if "changing pairable on succeeded" in text or "failed to set pairable" in text:
                break
            if "no default controller" in text:
                break
            time.sleep(0.05)
        send(f"pair {address}")
        deadline = time.monotonic() + timeout
        is_paired = False
        while time.monotonic() < deadline:
            text = output().lower()
            if any(token in text for token in PIN_REQUESTS):
                if not pin:
                    pending_prompt = True
                    break
                if not pin_sent:
                    send(pin)
                    pin_sent = True
            if device_bonded(address, ctl=ctl):
                is_paired = True
                break
            text = output().lower()
            # pair_device gives Bonded a short time to arrive after this message.
            if "pairing successful" in text:
                break
            if _pairing_error(text) or _exited_unreaped(proc):
                break
            time.sleep(0.2)

        # BlueZ reports Paired before the Pair call itself completes.
        if is_paired or "pairing successful" in output().lower():
            complete_deadline = time.monotonic() + PAIR_COMPLETE_TIMEOUT
            while time.monotonic() < complete_deadline:
                text = output().lower()
                if "pairing successful" in text or _pairing_error(text):
                    break
                if "is already paired" in text and (
                    "connection successful" in text or "failed to connect" in text
                ):
                    break
                if _exited_unreaped(proc):
                    break
                time.sleep(0.05)
    finally:
        # While a PIN or passkey prompt is open, "quit" would be sent as the answer.
        text = output().lower()
        if any(token in text for token in PIN_REQUESTS) and not pin_sent:
            pending_prompt = True
        if not _exited_unreaped(proc) and not pending_prompt:
            send("quit")
        try:
            proc.stdin.close()
        except OSError:
            pass
        # Wait without reaping, so the pid stays reserved and cannot be reused
        # before the process group is stopped.
        deadline = time.monotonic() + 3
        while proc.returncode is None and time.monotonic() < deadline:
            try:
                info = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            except ChildProcessError:
                break
            if info is not None:
                break
            time.sleep(0.02)
        # Also ends anything bluetoothctl started, and a session that ignored quit.
        stop_process_group(proc)
        thread.join(timeout=2)
        if not thread.is_alive():
            try:
                proc.stdout.close()
            except OSError:
                pass
    return output()


def pair_device(address, pin=None, ctl=None):
    if not ADDRESS_RE.match(address or ""):
        return {"ok": False, "error": "Invalid Bluetooth address", "needs_pin": False}
    if pin is not None:
        pin = str(pin).strip()
        if not pin or "\n" in pin or "\r" in pin:
            pin = None
    output = clean_output(_pair_session(address, pin=pin, ctl=ctl))
    if not device_bonded(address, ctl=ctl):
        lowered = output.lower()
        reported_success = "pairing successful" in lowered
        paired = device_paired(address, ctl=ctl)
        bonded = False
        # BlueZ can report the Bonded property over D-Bus slightly after pairing.
        if reported_success or paired:
            deadline = time.monotonic() + BOND_SETTLE_TIMEOUT
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(0.2, remaining))
                if device_bonded(address, ctl=ctl):
                    bonded = True
                    break
                paired = paired or device_paired(address, ctl=ctl)
            if not bonded:
                bonded = device_bonded(address, ctl=ctl)
        if not bonded:
            needs_pin = pin is None and any(
                token in lowered for token in PIN_REQUESTS
            )
            if needs_pin:
                error = "Enter the PIN or passkey for this device."
            elif reported_success or paired:
                error = (
                    "Pairing finished, but the link key was not stored "
                    "(Bonded: no), so the device would be forgotten later."
                )
            else:
                error = _pairing_error(output) or "Pairing did not complete"
            connected = not needs_pin and _device_flag(address, "connected", ctl=ctl)
            if (
                reported_success
                or paired
                or connected
                or "alreadyexists" in lowered
                or "is already paired" in lowered
            ):
                # Clear a partial pairing so the next Pair starts fresh.
                remove_device(address, ctl=ctl)
            return {
                "ok": False,
                "error": error,
                "needs_pin": needs_pin,
            }
    run_ctl(["trust", address], ctl=ctl)
    connected = connect_device(address, ctl=ctl)
    if not connected["ok"]:
        return {
            "ok": False,
            "error": f"Paired, but could not connect: {connected['error']}",
            "needs_pin": False,
        }
    return {"ok": True, "error": None, "needs_pin": False}


def connect_device(address, ctl=None):
    rc, out, err = run_ctl(["connect", address], ctl=ctl, timeout=20)
    if rc == 0 or _device_flag(address, "connected", ctl=ctl):
        return {"ok": True, "error": None}
    lines = [
        clean_line(line)
        for stream in (err, out)
        for line in clean_output(stream).splitlines()
    ]
    lines = [line for line in lines if line]
    error = next(
        (
            line for line in lines
            if any(token in line.lower() for token in (
                "failed to connect", "no default controller", "not available"
            ))
        ),
        lines[0] if lines else "Could not connect",
    )
    return {"ok": False, "error": error}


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
    global _bt_corner_signal_window
    app = BluetoothWindow(dg, Gtk, GLib, anchor=anchor)
    if anchor and isinstance(app.win, dg.CornerPanelWindow):
        _bt_corner_signal_window = app.win
    signal.signal(signal.SIGTERM, _ctl_signal)
    signal.signal(signal.SIGINT, _ctl_signal)
    app.show_all()
    Gtk.main()
    return 0


class BluetoothWindow:
    def __init__(self, dg, Gtk, GLib, anchor=None, host=None):
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.busy = False
        self.state = None
        self._suppress = False
        self.closed = False
        self._forget_pending = None
        if host is not None:
            # host: an EmbeddedSettingsPage of the combined Settings window (#661).
            self.win = host
        elif anchor:
            self.win = dg.open_settings_window("Bluetooth", 440, 620, subtitle="Loading…",
                                               anchor=anchor, app_id="bluetooth")
        else:
            self.win = dg.SettingsWindow("Bluetooth", 720, 640, subtitle="Loading…")
        self.win.add_header_button("Scan", self.on_scan, suggested=True, at_start=True)

        power_box, self.power_switch = dg.header_switch("Power", self.on_power)
        self.win.header.pack_end(power_box)

        self.scroll, self.body = dg.scrolled_card_list(self.win)
        self.win.connect("destroy", self._on_destroy)
        self.refresh(scan=False)

    def _on_destroy(self, *_args):
        self.closed = True
        self._stop_adapter_watch()
        stop_active_ctl(window=self)

    def _stop_adapter_watch(self):
        timer = getattr(self, "_adapter_watch", None)
        if timer is not None:
            self._adapter_watch = None
            self.GLib.source_remove(timer)

    def _sync_adapter_watch(self):
        if self.closed:
            return
        if not self.state or self.state["available"]:
            self._stop_adapter_watch()
            return
        if getattr(self, "_adapter_watch", None) is None and hasattr(self.GLib, "timeout_add"):
            self._adapter_watch = self.GLib.timeout_add(ADAPTER_POLL_MS, self._poll_adapter)

    def _poll_adapter(self):
        if self.closed or not self.state or self.state["available"]:
            self._adapter_watch = None
            return False
        if self.busy:
            return True
        adapters = system_adapters()
        if adapters != getattr(self, "_seen_adapters", ()):
            self._seen_adapters = adapters
            # BlueZ can register a newly attached adapter after the kernel lists it.
            self._adapter_retries = 3 if adapters else 0
        retries = getattr(self, "_adapter_retries", 0)
        if adapters and retries > 0:
            self._adapter_retries = retries - 1
            self.refresh(automatic=True)
        return True

    def show_all(self):
        self.win.show_all()

    def _run_async(self, status_msg, work, on_done):
        if self.busy:
            return
        self.busy = True
        self._seen_adapters = system_adapters()
        if status_msg:
            self.win.set_status(status_msg)

        def runner():
            _ctl_context.window = self
            try:
                result = work()
            finally:
                _ctl_context.window = None
            self.GLib.idle_add(self._finish_async, result, on_done)

        threading.Thread(target=runner, daemon=True).start()

    def _finish_async(self, result, on_done):
        if self.closed:
            return False
        self.busy = False
        on_done(result)
        self._sync_adapter_watch()
        mark = getattr(self.win, 'mark_content_ready', None)
        if callable(mark):
            mark()
        return False

    def refresh(self, scan=False, status_after=None, error_after=False, automatic=False):
        if self.busy:
            return

        def work():
            return collect_state(scan=scan)

        def done(state):
            self.state = state
            self.render(state)
            if status_after:
                self.win.set_status(status_after, error=error_after)
            elif not state["available"]:
                missing = state["error"] == "No Bluetooth adapter found"
                self.win.set_status(state["error"] or "Bluetooth unavailable", error=not missing)
                if missing and hasattr(self.win, "header"):
                    self.win.header.set_subtitle("Bluetooth")
            else:
                adapter = state["adapter"]
                power = "On" if adapter["powered"] else "Off"
                self.win.set_status(f"{adapter['name'] or 'Adapter'} · {power}")
                self.win.header.set_subtitle(adapter["name"] or adapter["address"] or "Bluetooth")

        if not system_adapters():
            self._seen_adapters = ()
            done(_no_adapter_state())
            mark = getattr(self.win, "mark_content_ready", None)
            if callable(mark):
                mark()
            self._sync_adapter_watch()
            return
        if automatic:
            self._run_async("", work, done)
            return
        self._run_async("Scanning for devices…" if scan else "Refreshing Bluetooth…", work, done)

    def render(self, state):
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.body)):
            for child in list(self.body.get_children()):
                self.body.remove(child)
            adapter = state["adapter"]
            pending = self._forget_pending
            if pending is not None and (not state["available"] or not adapter.get("powered")
                                        or not any(d["address"] == pending["address"]
                                                   for d in state["devices"])):
                self._forget_pending = pending = None
                self._hold(False)
            if pending is not None:
                self.body.pack_start(self._forget_confirm_card(pending), False, False, 0)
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
        # Bluetooth section titles were never given the nm-section-title style; keep that.
        self.dg.add_section_title(self.body, title, css_class=None)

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
            forget.connect("clicked", lambda _b, d=dev: self.ask_forget(d))
            card.pack_end(forget, False, False, 0)
        return card

    def _hold(self, hold):
        if hasattr(self.win, "set_hold_open"):
            self.win.set_hold_open(hold)

    def _prompt_pin(self, dev, hint=None):
        Gtk = self.Gtk
        self._hold(True)
        dialog = Gtk.Dialog(title=f"Pair {dev['name']}", transient_for=getattr(self.win, "window", self.win), modal=True)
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

    def ask_forget(self, dev):
        """Show the in-panel "Forget <name>?" confirmation before removing a device."""
        self._forget_pending = dict(dev)
        self._hold(True)
        if self.state is not None:
            self.render(self.state)

    def _cancel_forget(self, *_args):
        self._forget_pending = None
        self._hold(False)
        if self.state is not None:
            self.render(self.state)

    def _confirm_forget(self, *_args):
        dev = self._forget_pending
        self._forget_pending = None
        self._hold(False)
        if dev is not None:
            self.on_forget(dev)

    def _forget_confirm_card(self, dev):
        Gtk = self.Gtk
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ctx = card.get_style_context()
        ctx.add_class("card")
        label = Gtk.Label(label=f"Forget {dev['name']}?", xalign=0)
        label.set_line_wrap(True)
        card.pack_start(label, True, True, 0)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", self._cancel_forget)
        confirm = Gtk.Button(label="Confirm")
        self.dg.style(confirm, "destructive-action")
        confirm.connect("clicked", self._confirm_forget)
        card.pack_end(confirm, False, False, 0)
        card.pack_end(cancel, False, False, 0)
        return card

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
