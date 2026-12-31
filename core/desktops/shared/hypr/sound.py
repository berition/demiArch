#!/usr/bin/env python3
"""Native GTK3 Sound settings for demiArch (demiArch #122).

Replaces pavucontrol. Uses the shared demiArch GTK3 helper for the floating window, or a
southeast corner panel when opened from the bar with --anchor southeast.

  sound.py                     open the GTK3 Sound window
  sound.py --anchor southeast  open the bar corner panel
  sound.py --dump              print sinks, sources and streams as JSON (tests, headless)
  sound.py --cycle-output      switch to the next audio output (Super+A) and print its name
  sound.py --status            print cards, profiles, offered outputs and the saved choice
  sound.py watch               keep the chosen or HDMI output across HDMI disconnects (#605)
"""
from concurrent.futures import ThreadPoolExecutor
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

PACTL_TIMEOUT = 8


def pactl_binary(pactl=None):
    return pactl or os.environ.get("PACTL_BIN") or shutil.which("pactl") or "pactl"


def run_pactl(args, pactl=None, timeout=PACTL_TIMEOUT):
    cmd = [pactl_binary(pactl), *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "pactl is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "pactl timed out"
    except OSError as exc:
        return 1, "", str(exc)


def _volume_percent(volume):
    if isinstance(volume, dict):
        values = []
        for channel in volume.values():
            if isinstance(channel, dict) and "value_percent" in channel:
                raw = str(channel["value_percent"]).rstrip("%")
                try:
                    values.append(int(round(float(raw))))
                except ValueError:
                    continue
            elif isinstance(channel, (int, float)):
                values.append(int(round(channel)))
        if values:
            return max(0, min(150, int(round(sum(values) / len(values)))))
    if isinstance(volume, (int, float)):
        return max(0, min(150, int(round(volume))))
    return 0


def parse_short_list(output, kind):
    """Parse 'pactl list sinks short' / sources / sink-inputs."""
    items = []
    for raw in output.splitlines():
        parts = raw.split("\t")
        if len(parts) < 2:
            continue
        item = {
            "index": parts[0].strip(),
            "name": parts[1].strip(),
            "kind": kind,
            "description": parts[1].strip(),
            "volume": 0,
            "mute": False,
            "default": False,
        }
        if kind in ("sink", "source") and len(parts) >= 5:
            vol = parts[3] if len(parts) > 3 else ""
            if vol.endswith("%"):
                try:
                    item["volume"] = int(vol.rstrip("%"))
                except ValueError:
                    item["volume"] = 0
        items.append(item)
    return items


def parse_json_devices(payload, kind, default_name=""):
    items = []
    if not isinstance(payload, list):
        return items
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or ""
        desc = (entry.get("description") or entry.get("properties", {}).get("device.description")
                or name)
        items.append({
            "index": str(entry.get("index", "")),
            "name": name,
            "kind": kind,
            "description": desc,
            "volume": _volume_percent(entry.get("volume")),
            "mute": bool(entry.get("mute")),
            "default": bool(default_name) and name == default_name,
        })
    return items


def parse_json_streams(payload):
    items = []
    if not isinstance(payload, list):
        return items
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        props = entry.get("properties") or {}
        name = (props.get("application.name") or props.get("media.name")
                or entry.get("name") or f"Stream {entry.get('index', '')}")
        items.append({
            "index": str(entry.get("index", "")),
            "name": name,
            "kind": "stream",
            "description": props.get("media.name") or name,
            "volume": _volume_percent(entry.get("volume")),
            "mute": bool(entry.get("mute")),
            "default": False,
        })
    return items


def _default_name(kind, pactl=None):
    rc, out, _ = run_pactl(["get-default-" + kind], pactl=pactl)
    if rc == 0:
        return out.strip()
    rc, out, _ = run_pactl(["info"], pactl=pactl)
    if rc != 0:
        return ""
    key = "Default Sink:" if kind == "sink" else "Default Source:"
    for line in out.splitlines():
        if line.startswith(key):
            return line.split(":", 1)[1].strip()
    return ""


def _defaults_from_info(info_output):
    """Extract Default Sink and Default Source from 'pactl info' stdout."""
    default_sink = ""
    default_source = ""
    for line in (info_output or "").splitlines():
        if line.startswith("Default Sink:"):
            default_sink = line.split(":", 1)[1].strip()
        elif line.startswith("Default Source:"):
            default_source = line.split(":", 1)[1].strip()
    return default_sink, default_source


def collect_state(pactl=None):
    """Snapshot of outputs, inputs and application streams."""
    rc, info_out, err = run_pactl(["info"], pactl=pactl)
    if rc == 127:
        return {
            "available": False,
            "error": "pactl is not installed. Install PipeWire Pulse to manage sound.",
            "sinks": [],
            "sources": [],
            "streams": [],
            "default_sink": "",
            "default_source": "",
        }
    if rc != 0:
        return {
            "available": False,
            "error": (err or "Sound server is not running").strip().splitlines()[0],
            "sinks": [],
            "sources": [],
            "streams": [],
            "default_sink": "",
            "default_source": "",
        }

    default_sink, default_source = _defaults_from_info(info_out)
    if not default_sink:
        default_sink = _default_name("sink", pactl=pactl)
    if not default_source:
        default_source = _default_name("source", pactl=pactl)

    def load(kind_cmd, kind, default_name=""):
        rc_json, out_json, _ = run_pactl(["-f", "json", "list", kind_cmd], pactl=pactl)
        if rc_json == 0 and out_json.strip().startswith("["):
            try:
                payload = json.loads(out_json)
            except json.JSONDecodeError:
                payload = None
            if payload is not None:
                if kind == "stream":
                    return parse_json_streams(payload)
                return parse_json_devices(payload, kind, default_name)
        rc_short, out_short, _ = run_pactl(["list", kind_cmd, "short"], pactl=pactl)
        items = parse_short_list(out_short if rc_short == 0 else "", kind if kind != "stream" else "stream")
        for item in items:
            item["default"] = bool(default_name) and item["name"] == default_name
        return items

    def load_cards():
        try:
            return list_cards(pactl=pactl)
        except Exception:  # never leave the Sound panel stuck on a card-data error
            return []

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_sinks = pool.submit(load, "sinks", "sink", default_sink)
        f_sources = pool.submit(load, "sources", "source", default_source)
        f_streams = pool.submit(load, "sink-inputs", "stream")
        f_cards = pool.submit(load_cards)
        sinks = f_sinks.result()
        sources = f_sources.result()
        streams = f_streams.result()
        cards = f_cards.result()
    # Outputs on the card's other profiles (#605). Card data that cannot be read leaves the
    # sink list as it is.
    try:
        sinks = sinks + profile_outputs(cards, sinks)
    except Exception:
        pass
    return {
        "available": True,
        "error": None,
        "sinks": sinks,
        "sources": sources,
        "streams": streams,
        "default_sink": default_sink,
        "default_source": default_source,
    }


def set_sink_volume(name, percent, pactl=None):
    percent = max(0, min(150, int(percent)))
    rc, _, err = run_pactl(["set-sink-volume", name, f"{percent}%"], pactl=pactl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not set volume")}


def set_source_volume(name, percent, pactl=None):
    percent = max(0, min(150, int(percent)))
    rc, _, err = run_pactl(["set-source-volume", name, f"{percent}%"], pactl=pactl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not set volume")}


def set_stream_volume(index, percent, pactl=None):
    percent = max(0, min(150, int(percent)))
    rc, _, err = run_pactl(["set-sink-input-volume", str(index), f"{percent}%"], pactl=pactl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not set volume")}


def set_sink_mute(name, mute, pactl=None):
    rc, _, err = run_pactl(["set-sink-mute", name, "1" if mute else "0"], pactl=pactl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not change mute")}


def set_default_sink(name, pactl=None):
    rc, _, err = run_pactl(["set-default-sink", name], pactl=pactl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not set the output")}


def set_default_source(name, pactl=None):
    rc, _, err = run_pactl(["set-default-source", name], pactl=pactl)
    return {"ok": rc == 0, "error": None if rc == 0 else (err.strip() or "Could not set the input")}


def run_gui(anchor=None):
    try:
        import demiarch_gtk as dg
        from gi.repository import Gdk, Gtk
    except (ImportError, ValueError):
        print("sound: GTK3 (python-gobject, gtk3) is not available", file=sys.stderr)
        return 1

    dg.init(dg.PANEL_CLASS if anchor else dg.APP_CLASS)
    app = SoundWindow(dg, Gtk, Gdk, anchor=anchor, defer_load=True)
    app.show_all()
    Gtk.main()
    return 0


class SoundWindow:
    def __init__(self, dg, Gtk, Gdk, anchor=None, host=None, defer_load=False):
        self.dg, self.Gtk = dg, Gtk
        self.state = None
        self._suppress = False
        self._destroyed = False
        self._load_gen = 0
        self._anchor = anchor
        title = "Sound"
        if host is not None:
            # host: an EmbeddedSettingsPage of the combined Settings window (#661).
            self.win = host
        elif anchor:
            self.win = dg.open_settings_window(title, 440, 620, subtitle="Loading…",
                                               anchor=anchor, app_id="sound")
        else:
            self.win = dg.SettingsWindow(title, 720, 640, subtitle="Loading…")
        self.win.connect("destroy", self._on_destroy)
        self.win.add_header_button("Refresh", self.on_refresh, at_start=True)

        mute_box, self.mute_switch = dg.header_switch("Mute", self.on_mute)
        self.win.header.pack_end(mute_box)

        self.scroll, self.body = dg.scrolled_card_list(self.win)
        if defer_load:
            self._render_placeholder()
            from gi.repository import GLib
            GLib.idle_add(self.refresh_async)
        else:
            self.refresh()

    def _on_destroy(self, *_args):
        self._destroyed = True

    def _render_placeholder(self):
        """Render lightweight placeholders before first paint so the panel maps immediately."""
        for child in list(self.body.get_children()):
            self.body.remove(child)
        for heading in ("Output", "Input", "Applications"):
            self._section(heading)
            self.body.pack_start(self._empty("Loading…"), False, False, 0)
        self.win.set_status("Loading sound devices…")
        self.body.show_all()

    def show_all(self):
        self.win.show_all()

    def _apply_state(self, state, status_after=None, error_after=False):
        if self._destroyed:
            return False
        self.state = state
        self.render(self.state)
        if status_after:
            self.win.set_status(status_after, error=error_after)
        elif not self.state["available"]:
            self.win.set_status(self.state["error"] or "Sound unavailable", error=True)
        else:
            sink = next((s for s in self.state["sinks"] if s["default"]), None)
            if sink:
                muted = "muted" if sink["mute"] else f"{sink['volume']}%"
                self.win.set_status(f"{sink['description']} · {muted}")
                self.win.header.set_subtitle(sink["description"])
            else:
                self.win.set_status("No output devices")
                self.win.header.set_subtitle("No output")
        return False

    def refresh_async(self, status_after=None, error_after=False):
        if self._destroyed:
            return False
        from gi.repository import GLib
        self._load_gen += 1
        gen = self._load_gen

        def _work():
            state = collect_state()
            def _done():
                if self._destroyed or gen != self._load_gen:
                    return False
                return self._apply_state(state, status_after=status_after, error_after=error_after)
            GLib.idle_add(_done)

        threading.Thread(target=_work, name="sound-load", daemon=True).start()
        return False

    def refresh(self, status_after=None, error_after=False):
        self._load_gen += 1
        self._apply_state(collect_state(), status_after=status_after, error_after=error_after)

    def render(self, state):
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.body)):
            for child in list(self.body.get_children()):
                self.body.remove(child)
            default_sink = next((s for s in state["sinks"] if s["default"]), None)
            self._suppress = True
            self.mute_switch.set_active(bool(default_sink and default_sink["mute"]))

            if not state["available"]:
                self.body.pack_start(self._empty(state["error"] or "Sound server is not running."),
                                     False, False, 0)
                self.body.show_all()
                return

            self._section("Output")
            if default_sink:
                self.body.pack_start(self._volume_card(default_sink, self.on_sink_volume), False, False, 0)
            if not state["sinks"]:
                self.body.pack_start(self._empty("No output devices found."), False, False, 0)
            else:
                for sink in state["sinks"]:
                    self.body.pack_start(self._device_card(sink, "sink"), False, False, 0)

            self._section("Input")
            default_source = next((s for s in state["sources"] if s["default"]), None)
            if default_source:
                self.body.pack_start(self._volume_card(default_source, self.on_source_volume),
                                     False, False, 0)
            if not state["sources"]:
                self.body.pack_start(self._empty("No input devices found."), False, False, 0)
            else:
                for source in state["sources"]:
                    self.body.pack_start(self._device_card(source, "source"), False, False, 0)

            self._section("Applications")
            if not state["streams"]:
                self.body.pack_start(self._empty("No application streams playing."), False, False, 0)
            else:
                for stream in state["streams"]:
                    self.body.pack_start(self._volume_card(stream, self.on_stream_volume), False, False, 0)
            self.body.show_all()
            self._suppress = False

    def _section(self, title):
        self.dg.add_section_title(self.body, title)

    def _empty(self, message):
        card = self.Gtk.Box()
        self.dg.style(card, "demiarch-card")
        lbl = self.Gtk.Label(label=message, xalign=0)
        lbl.set_line_wrap(True)
        card.pack_start(lbl, True, True, 0)
        return card

    def _volume_card(self, item, callback):
        Gtk = self.Gtk
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card", *(["active"] if item.get("default") else []))
        name = Gtk.Label(label=item["description"], xalign=0)
        name.set_ellipsize(3)
        self.dg.style(name, "name")
        card.pack_start(name, False, False, 0)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 1)
        scale.set_value(item["volume"])
        scale.set_draw_value(True)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.connect("value-changed", lambda s, it=item: callback(it, int(s.get_value())))
        card.pack_start(scale, False, False, 0)
        return card

    def _device_card(self, item, kind):
        Gtk = self.Gtk
        card = Gtk.Box(spacing=10)
        self.dg.style(card, "demiarch-card", *(["active"] if item["default"] else []))
        info = Gtk.Label(label=item["description"], xalign=0)
        info.set_ellipsize(3)
        card.pack_start(info, True, True, 0)
        if item["default"]:
            badge = Gtk.Label(label="Default")
            self.dg.style(badge, "demiarch-badge")
            card.pack_start(badge, False, False, 0)
        else:
            btn = Gtk.Button(label="Use")
            self.dg.style(btn, "suggested-action")
            if kind == "sink":
                btn.connect("clicked", lambda _b, n=item["name"]: self.on_default_sink(n))
            else:
                btn.connect("clicked", lambda _b, n=item["name"]: self.on_default_source(n))
            card.pack_end(btn, False, False, 0)
        return card

    def on_refresh(self, _btn=None):
        self.refresh()

    def on_mute(self, _switch, active):
        if self._suppress:
            return False
        sink = next((s for s in (self.state or {}).get("sinks", []) if s["default"]), None)
        if not sink:
            return False
        res = set_sink_mute(sink["name"], active)
        self.refresh(res["error"] if not res["ok"] else ("Muted" if active else "Unmuted"),
                     error_after=not res["ok"])
        return True

    def on_sink_volume(self, item, percent):
        if self._suppress:
            return
        res = set_sink_volume(item["name"] or "@DEFAULT_SINK@", percent)
        if not res["ok"]:
            self.win.set_status(res["error"], error=True)

    def on_source_volume(self, item, percent):
        if self._suppress:
            return
        res = set_source_volume(item["name"] or "@DEFAULT_SOURCE@", percent)
        if not res["ok"]:
            self.win.set_status(res["error"], error=True)

    def on_stream_volume(self, item, percent):
        if self._suppress:
            return
        res = set_stream_volume(item["index"], percent)
        if not res["ok"]:
            self.win.set_status(res["error"], error=True)

    def on_default_sink(self, name):
        res = choose_output(name)
        self.refresh(res["error"] if not res["ok"] else "Default output changed",
                     error_after=not res["ok"])

    def on_default_source(self, name):
        res = set_default_source(name)
        self.refresh(res["error"] if not res["ok"] else "Default input changed",
                     error_after=not res["ok"])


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



def cycle_output(pactl=None):
    """Switch the default output to the next sink, and move playback there (Super+A).

    Returns (ok, message). The message names the new output, or says why nothing changed.
    """
    state = collect_state(pactl=pactl)
    if state.get("error"):
        return False, state["error"]
    sinks = [s for s in state.get("sinks", []) if s.get("name")]
    if not sinks:
        return False, "No audio output found"
    if len(sinks) == 1:
        return True, "Only one audio output: " + (sinks[0].get("description") or sinks[0]["name"])
    current = state.get("default_sink") or ""
    index = next((i for i, s in enumerate(sinks) if s["name"] == current), -1)
    if index < 0:
        # The default may be an output whose profile entry is listed under another name.
        index = next((i for i, s in enumerate(sinks) if s.get("default")), -1)
    nxt = sinks[(index + 1) % len(sinks)]
    # choose_output switches the card profile when needed, moves streams and saves the pick.
    result = choose_output(nxt["name"], pactl=pactl)
    if not result["ok"]:
        return False, result["error"] or "Could not switch the audio output"
    return True, "Output: " + (nxt.get("description") or nxt["name"])


# ───────────────────────────────────────────── outputs on other card profiles (#605) ──
# An HDA card exposes only the sinks of its active profile, so an HDMI output on another
# profile is invisible while the card is on analog. Card data from "pactl -f json list cards"
# lists every profile and port, so available stereo outputs of the other profiles are offered
# too, and picking one switches the card profile. A user's explicit choice is saved in
# ~/.local/state/demiarch/sound-output.json. Without a saved choice, an available HDMI output
# is preferred when the card's analog output ports report nothing connected. Without a saved
# choice, a built-in card found active on an available HDMI/DisplayPort output (for example
# after a manual "wpctl set-profile") gets that output remembered as the one to restore; it is
# marked "remembered" and an explicit pick replaces it. "sound.py watch" repeats the check at
# login and when cards or sinks change (HDMI standby or input change).

import time

PROFILE_PREFIX = "profile:"
SINK_WAIT_SECONDS = 3.0
STREAM_RECHECK_SECONDS = 0.8
WATCH_DEBOUNCE_SECONDS = 1.5
WATCH_RETRY_LIMIT = 3
WATCH_RETRY_WINDOW = 60.0
SERVER_WAIT_SECONDS = 30.0


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "demiarch")


def choice_path():
    return os.path.join(state_dir(), "sound-output.json")


def action_log_path():
    return os.path.join(state_dir(), "sound-output.log")


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def load_choice():
    data = _read_json(choice_path(), None)
    # The sink may be empty for a moment while a profile switch is still running.
    return data if isinstance(data, dict) and (data.get("sink") or data.get("output")) else None


def save_choice(choice):
    """Save an explicit pick, or the choice written just before a pick's switch."""
    choice = dict(choice)
    choice["saved_at"] = int(time.time())
    _write_json(choice_path(), choice)


def _choice_snapshot():
    try:
        with open(choice_path(), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def _restore_choice(snapshot):
    """Put back the saved choice as it was before a failed pick (remove it if there was none)."""
    if snapshot is None:
        try:
            os.remove(choice_path())
        except OSError:
            pass
        return
    try:
        with open(choice_path(), "w", encoding="utf-8") as fh:
            fh.write(snapshot)
    except OSError:
        pass


def remember_output(card, output):
    """Remember an active HDMI output as the one to restore, only if nothing is saved yet.

    The file is created exclusively, so an explicit pick written meanwhile is never replaced.
    """
    prefix = _card_sink_prefix(card.get("name"))
    active = _profile_parts(card.get("active_profile") or "")[0]
    choice = {"card": card.get("name"), "output": output,
              "sink": f"{prefix}.{active}" if prefix else "", "remembered": True,
              "saved_at": int(time.time())}
    path = choice_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except OSError:
        return load_choice()
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(choice, fh, indent=2)
    record_action(f"remembered: {card.get('name')} {output} (active HDMI output, no saved choice)")
    return choice


def record_action(text):
    try:
        os.makedirs(state_dir(), exist_ok=True)
        with open(action_log_path(), "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def last_action():
    try:
        with open(action_log_path(), encoding="utf-8") as fh:
            lines = [line.strip() for line in fh if line.strip()]
        return lines[-1] if lines else ""
    except OSError:
        return ""


def list_cards(pactl=None):
    """Cards from pactl JSON, or None when card data cannot be read."""
    rc, out, _ = run_pactl(["-f", "json", "list", "cards"], pactl=pactl)
    if rc != 0 or not out.strip().startswith("["):
        return None
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, list) else None


def _avail(value):
    """True / False for an availability value, None when unknown."""
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in ("yes", "available", "true", "1"):
        return True
    if text in ("no", "not available", "false", "0", "unavailable"):
        return False
    return None


def _profile_parts(profile):
    """('hdmi-stereo', 'input:analog-stereo') for 'output:hdmi-stereo+input:analog-stereo'."""
    output, _, inp = str(profile).partition("+")
    if not output.startswith("output:"):
        return "", inp
    return output[len("output:"):], inp


def _is_stereo_output(output):
    return bool(output) and "stereo" in output and "surround" not in output


def _stereo_output(output):
    """Stereo output of the same port: hdmi-surround-extra1 -> hdmi-stereo-extra1."""
    match = re.match(r"^((?:hdmi|displayport))-surround\d*(-extra\d+)?$", str(output))
    if match:
        return match.group(1) + "-stereo" + (match.group(2) or "")
    return output


def _is_hdmi_output(output):
    return str(output).startswith("hdmi") or str(output).startswith("displayport")


def _is_iec958(text):
    text = str(text).lower()
    return "iec958" in text or "spdif" in text


def _is_external_sink(name):
    low = str(name).lower()
    return low.startswith("bluez") or "usb" in low or ".usb-" in low


def _card_sink_prefix(card_name):
    name = str(card_name)
    return "alsa_output." + name[len("alsa_card."):] if name.startswith("alsa_card.") else None


def _sink_output(sink_name, card_name):
    prefix = _card_sink_prefix(card_name)
    if prefix and str(sink_name).startswith(prefix + "."):
        return str(sink_name)[len(prefix) + 1:]
    return ""


def _card_ports(card):
    ports = card.get("ports")
    if isinstance(ports, dict):
        result = []
        for name, port in ports.items():
            if isinstance(port, dict):
                port = dict(port)
                port.setdefault("name", name)
                result.append(port)
        return result
    return [p for p in ports if isinstance(p, dict)] if isinstance(ports, list) else []


def _port_profiles(port):
    profiles = port.get("profiles")
    return [str(p) for p in profiles] if isinstance(profiles, list) else []


def _output_ports(card, output):
    found = []
    for port in _card_ports(card):
        if str(port.get("name", "")).startswith("analog-input") or "input" in str(port.get("name", "")).split("-")[1:2]:
            continue
        for prof in _port_profiles(port):
            if _profile_parts(prof)[0] == output:
                found.append(port)
                break
    return found


def _monitor_name(ports):
    for port in ports:
        props = port.get("properties") or {}
        if isinstance(props, dict):
            for key in ("device.product.name", "monitor.name"):
                value = props.get(key)
                if value and str(value).strip():
                    return str(value).strip()
    return ""


def card_outputs(card):
    """Available stereo outputs of one card, one entry per output, across all profiles.

    Each entry: output, profile (the profile to activate), available, priority, label, ports.
    """
    profiles = card.get("profiles")
    if not isinstance(profiles, dict):
        return []
    active = str(card.get("active_profile") or "")
    _, active_input = _profile_parts(active)
    grouped = {}
    for pname, info in profiles.items():
        info = info if isinstance(info, dict) else {}
        output, inp = _profile_parts(pname)
        if not _is_stereo_output(output) or _is_iec958(output):
            continue
        if _avail(info.get("available")) is False:
            continue
        try:
            priority = int(info.get("priority") or 0)
        except (TypeError, ValueError):
            priority = 0
        grouped.setdefault(output, []).append((pname, inp, priority))
    entries = []
    for output, candidates in grouped.items():
        ports = _output_ports(card, output)
        if ports and all(_avail(p.get("availability", p.get("available"))) is False for p in ports):
            continue
        # Keep the current input part of the profile when a matching profile exists.
        same_input = [c for c in candidates if c[1] == active_input]
        pool = same_input or candidates
        pool.sort(key=lambda c: -c[2])
        pname, _, priority = pool[0]
        label = _output_label(output, ports)
        entries.append({
            "output": output,
            "profile": pname,
            "priority": max(c[2] for c in candidates),
            "label": label,
            "available_ports": any(_avail(p.get("availability", p.get("available"))) is True for p in ports),
        })
    entries.sort(key=lambda e: -e["priority"])
    return entries


def _output_label(output, ports):
    if output.startswith("hdmi") or output.startswith("displayport"):
        base = "HDMI" if output.startswith("hdmi") else "DisplayPort"
        if "-extra" in output:
            base += " " + output.split("-extra", 1)[1]
        monitor = _monitor_name(ports)
        if not monitor:
            for port in ports:
                desc = str(port.get("description") or "")
                if desc and desc.lower() not in ("hdmi / displayport", "hdmi", "displayport"):
                    monitor = desc
                    break
        return f"{base} · {monitor}" if monitor else base
    for port in ports:
        desc = str(port.get("description") or "")
        if desc:
            return desc if "analog" in desc.lower() else "Analog · " + desc
    return "Analog" if output.startswith("analog") else output


def analog_disconnected(card):
    """True when the card has analog output ports and all of them report unavailable."""
    ports = [p for p in _card_ports(card)
             if str(p.get("name", "")).startswith("analog-output")]
    if not ports:
        return False
    return all(_avail(p.get("availability", p.get("available"))) is False for p in ports)


def profile_outputs(cards, sinks):
    """Extra output entries for outputs that have no sink right now."""
    extras = []
    sink_names = {s.get("name", "") for s in sinks}
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        cname = str(card.get("name") or "")
        prefix = _card_sink_prefix(cname)
        if not prefix or _is_external_sink(cname):
            continue
        active_output = _profile_parts(card.get("active_profile") or "")[0]
        for entry in card_outputs(card):
            if entry["output"] == active_output:
                continue
            if any(_sink_output(n, cname) == entry["output"] for n in sink_names):
                continue
            extras.append({
                "index": "",
                "name": PROFILE_PREFIX + cname + "::" + entry["profile"],
                "kind": "sink",
                "description": entry["label"],
                "volume": 0,
                "mute": False,
                "default": False,
                "profile_switch": True,
                "card": cname,
                "profile": entry["profile"],
                "output": entry["output"],
            })
    return extras


def _json_list(kind_cmd, pactl=None):
    rc, out, _ = run_pactl(["-f", "json", "list", kind_cmd], pactl=pactl)
    if rc == 0 and out.strip().startswith("["):
        try:
            data = json.loads(out)
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _sink_names(pactl=None):
    names = []
    for entry in _json_list("sinks", pactl=pactl):
        if isinstance(entry, dict) and entry.get("name"):
            names.append(str(entry["name"]))
    if not names:
        rc, out, _ = run_pactl(["list", "sinks", "short"], pactl=pactl)
        if rc == 0:
            names = [line.split("\t")[1].strip() for line in out.splitlines() if "\t" in line]
    return names


def move_streams(sink_name, pactl=None):
    """Move every playback stream to sink_name, including streams pinned to another sink."""
    moved = 0
    rc, out, _ = run_pactl(["list", "sink-inputs", "short"], pactl=pactl)
    if rc != 0:
        return 0
    for line in out.splitlines():
        parts = line.split("\t")
        stream = parts[0].strip()
        if stream.isdigit():
            rc_move, _, _ = run_pactl(["move-sink-input", stream, sink_name], pactl=pactl)
            moved += rc_move == 0
    return moved


def move_streams_settled(sink_name, pactl=None, recheck=STREAM_RECHECK_SECONDS):
    move_streams(sink_name, pactl=pactl)
    if recheck and recheck > 0:
        time.sleep(recheck)
        move_streams(sink_name, pactl=pactl)


def _find_card(cards, cname):
    return next((c for c in cards or [] if isinstance(c, dict) and c.get("name") == cname), None)


def _wait_for_sink(card_name, output, pactl=None, timeout=SINK_WAIT_SECONDS):
    deadline = time.monotonic() + timeout
    while True:
        for name in _sink_names(pactl=pactl):
            if _sink_output(name, card_name) == output:
                return name
        if time.monotonic() >= deadline:
            return ""
        time.sleep(0.2)


def activate_output(card_name, profile, output, pactl=None, recheck=STREAM_RECHECK_SECONDS):
    """Switch card_name to profile, make its sink the default and move streams there."""
    cards = list_cards(pactl=pactl)
    card = _find_card(cards, card_name)
    if card is None or str(card.get("active_profile") or "") != profile:
        rc, _, err = run_pactl(["set-card-profile", card_name, profile], pactl=pactl)
        if rc != 0:
            return {"ok": False, "error": err.strip() or "Could not switch the sound profile"}
    sink = _wait_for_sink(card_name, output, pactl=pactl)
    if not sink:
        return {"ok": False, "error": "The new output did not appear"}
    if _default_name("sink", pactl=pactl) != sink:
        result = set_default_sink(sink, pactl=pactl)
        if not result["ok"]:
            return result
    move_streams_settled(sink, pactl=pactl, recheck=recheck)
    return {"ok": True, "error": None, "sink": sink}


def _choice_for_sink(sink_name, cards):
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        output = _sink_output(sink_name, card.get("name"))
        if output:
            return {"card": card.get("name"), "output": _stereo_output(output), "sink": sink_name}
    return {"card": "", "output": "", "sink": sink_name}


def choose_output(name, pactl=None, recheck=STREAM_RECHECK_SECONDS):
    """A user picked an output in the Sound window, the bar panel or cycle-output.

    The pick is saved before switching, so the watcher does not fight a slow switch, and
    the previous saved choice is restored if the switch fails. An explicit pick replaces a
    remembered output.
    """
    cards = list_cards(pactl=pactl)
    previous = _choice_snapshot()
    if name.startswith(PROFILE_PREFIX):
        cname, _, profile = name[len(PROFILE_PREFIX):].partition("::")
        output = _profile_parts(profile)[0]
        # The sink name is not known until the profile has switched; readers accept "".
        save_choice({"card": cname, "output": _stereo_output(output), "sink": ""})
        result = activate_output(cname, profile, output, pactl=pactl, recheck=recheck)
        if result["ok"]:
            save_choice({"card": cname, "output": _stereo_output(output), "sink": result["sink"]})
        else:
            _restore_choice(previous)
        return result
    save_choice(_choice_for_sink(name, cards))
    result = set_default_sink(name, pactl=pactl)
    if not result["ok"]:
        _restore_choice(previous)
        return result
    move_streams_settled(name, pactl=pactl, recheck=recheck)
    result["sink"] = name
    return result


def _best_hdmi(card):
    hdmi = [e for e in card_outputs(card) if _is_hdmi_output(e["output"])]
    hdmi.sort(key=lambda e: (not e["available_ports"], -e["priority"]))
    return hdmi[0] if hdmi else None


def desired_output(card, choice, default_sink):
    """(entry, reason) the card should use, or (None, reason) to leave it alone."""
    cname = str(card.get("name") or "")
    outputs = {e["output"]: e for e in card_outputs(card)}
    if choice and choice.get("card") == cname and choice.get("output") in outputs:
        return outputs[choice["output"]], "saved choice"
    if choice and choice.get("card") == cname and choice.get("output"):
        # The saved output is not available right now: keep it saved, change nothing.
        if not _is_hdmi_output(choice["output"]):
            return None, "saved choice unavailable"
    if choice and choice.get("card") != cname:
        return None, "saved choice is on another device"
    if analog_disconnected(card):
        hdmi = _best_hdmi(card)
        if hdmi:
            return hdmi, "HDMI preferred while analog is disconnected"
    return None, "nothing to change"


def reconcile(pactl=None, reason="check", recheck=STREAM_RECHECK_SECONDS, attempts=None):
    """Apply the saved choice or the automatic HDMI preference. Idempotent.

    Never changes a USB or Bluetooth default, a default on another device, or an IEC958
    output. The only saved choice it writes is a remembered active HDMI output, and only
    when nothing is saved yet. Returns a short description.
    """
    cards = list_cards(pactl=pactl)
    if cards is None:
        return "card data unavailable"
    default = _default_name("sink", pactl=pactl)
    if _is_external_sink(default):
        return "default is USB or Bluetooth, left unchanged"
    if _is_iec958(default):
        return "default is optical S/PDIF (IEC958), left unchanged"
    choice = load_choice()
    notes = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        cname = str(card.get("name") or "")
        if not _card_sink_prefix(cname) or _is_external_sink(cname):
            continue
        active = str(card.get("active_profile") or "")
        if _is_iec958(active):
            continue
        if default and _sink_output(default, cname) == "" and not default.startswith("auto_null"):
            notes.append(f"{cname}: default output is on another device")
            continue
        active_output = _profile_parts(active)[0]
        if not choice and _is_hdmi_output(active_output):
            stereo = _stereo_output(active_output)
            if stereo in {e["output"] for e in card_outputs(card)}:
                choice = remember_output(card, stereo)
        entry, why = desired_output(card, choice, default)
        if not entry:
            notes.append(f"{cname}: {why}")
            continue
        current_output = _profile_parts(active)[0]
        target_sink = next((n for n in _sink_names(pactl=pactl)
                            if _sink_output(n, cname) == entry["output"]), "")
        if (current_output != entry["output"] and _is_hdmi_output(current_output)
                and _stereo_output(current_output) == entry["output"]):
            # A working surround profile on the same HDMI port counts as the stereo target.
            notes.append(f"{cname}: already on {current_output}")
            continue
        if current_output == entry["output"] and (not target_sink or default == target_sink):
            notes.append(f"{cname}: already on {entry['output']}")
            continue
        key = cname + "|" + entry["output"]
        if attempts is not None:
            now = time.monotonic()
            history = [t for t in attempts.get(key, []) if now - t < WATCH_RETRY_WINDOW]
            if len(history) >= WATCH_RETRY_LIMIT:
                attempts[key] = history
                notes.append(f"{cname}: {entry['output']} kept reverting, not retrying for now")
                continue
            history.append(now)
            attempts[key] = history
        if current_output == entry["output"] and target_sink:
            result = set_default_sink(target_sink, pactl=pactl)
            if result["ok"]:
                move_streams_settled(target_sink, pactl=pactl, recheck=recheck)
        else:
            result = activate_output(cname, entry["profile"], entry["output"], pactl=pactl,
                                     recheck=recheck)
        text = f"{reason}: {cname} -> {entry['output']} ({why})"
        if not result["ok"]:
            text += " failed: " + (result.get("error") or "")
        record_action(text)
        notes.append(text)
    return "; ".join(notes) if notes else "no built-in sound card"


def _session_alive():
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not sig or not runtime:
        return True
    base = os.path.join(runtime, "hypr", sig)
    return os.path.exists(os.path.join(base, ".socket2.sock")) or os.path.exists(os.path.join(base, ".socket.sock"))


def watch(pactl=None):
    """Single-instance, event-driven output watcher. Blocks on 'pactl subscribe'."""
    import fcntl
    import select
    runtime = os.environ.get("XDG_RUNTIME_DIR") or state_dir()
    try:
        os.makedirs(runtime, exist_ok=True)
        lock = open(os.path.join(runtime, "demiarch-sound-output.lock"), "w", encoding="utf-8")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0
    deadline = time.monotonic() + SERVER_WAIT_SECONDS
    while run_pactl(["info"], pactl=pactl)[0] != 0:
        if time.monotonic() >= deadline or not _session_alive():
            return 0
        time.sleep(1)
    reconcile(pactl=pactl, reason="login")
    attempts = {}
    failures = 0
    while _session_alive() and failures < 5:
        try:
            proc = subprocess.Popen([pactl_binary(pactl), "subscribe"], stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return 0
        started = time.monotonic()
        pending = None
        buffer = b""
        try:
            while _session_alive():
                timeout = None if pending is None else max(0.0, pending - time.monotonic())
                ready, _, _ = select.select([proc.stdout], [], [], timeout if timeout is not None else 30)
                if ready:
                    # Read raw bytes so every event in a burst is seen; a buffered readline
                    # can hold later lines back while select waits.
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    if not chunk:
                        break
                    *lines, buffer = (buffer + chunk).split(b"\n")
                    for raw in lines:
                        line = raw.decode("utf-8", "replace")
                        if " on card " in line or " on sink " in line or " on server" in line:
                            if pending is None:
                                pending = time.monotonic() + WATCH_DEBOUNCE_SECONDS
                if pending is not None and time.monotonic() >= pending:
                    pending = None
                    reconcile(pactl=pactl, reason="change", attempts=attempts)
                elif not _session_alive():
                    break
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        failures = 0 if time.monotonic() - started > 30 else failures + 1
        if _session_alive():
            time.sleep(2)
            reconcile(pactl=pactl, reason="reconnect", attempts=attempts)
    return 0


def status_text(pactl=None):
    lines = []
    default = _default_name("sink", pactl=pactl)
    lines.append("Default output: " + (default or "none"))
    cards = list_cards(pactl=pactl)
    if cards is None:
        lines.append("Card data: unavailable (listing sinks only)")
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        lines.append(f"Card: {card.get('name')}  active profile: {card.get('active_profile')}")
        for entry in card_outputs(card):
            lines.append(f"  output: {entry['output']}  profile: {entry['profile']}  {entry['label']}")
        if analog_disconnected(card):
            lines.append("  analog output: nothing connected")
    state = collect_state(pactl=pactl)
    lines.append("Offered outputs:")
    for sink in state.get("sinks", []):
        mark = " (default)" if sink.get("default") else ""
        switch = " (switches profile)" if sink.get("profile_switch") else ""
        lines.append(f"  {sink.get('description')}{mark}{switch}")
    choice = load_choice()
    remembered = " (remembered active HDMI output)" if choice and choice.get("remembered") else ""
    lines.append("Saved choice: " + (f"{choice.get('card') or 'device'} {choice.get('output') or choice.get('sink')}{remembered}"
                                     if choice else "none"))
    lines.append("Last automatic action: " + (last_action() or "none"))
    return "\n".join(lines)

def main(argv):
    anchor, rest = _take_anchor(argv)
    if "--watch" in rest or "watch" in rest:
        return watch()
    if "--reconcile" in rest:
        print(reconcile(reason="manual"))
        return 0
    if "--status" in rest:
        print(status_text())
        return 0
    if "--dump" in rest:
        print(json.dumps(collect_state(), indent=2))
        return 0
    if "--cycle-output" in rest:
        ok, message = cycle_output()
        print(message)
        return 0 if ok else 1
    return run_gui(anchor=anchor)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
