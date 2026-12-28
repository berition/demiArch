#!/usr/bin/env python3
"""Native GTK3 Sound settings for demiArch (demiArch #122).

Replaces pavucontrol. Uses the shared demiArch GTK3 helper for the floating window, or a
southeast corner panel when opened from the bar with --anchor southeast.

  sound.py                     open the GTK3 Sound window
  sound.py --anchor southeast  open the bar corner panel
  sound.py --dump              print sinks, sources and streams as JSON (tests, headless)
  sound.py --cycle-output      switch to the next audio output (Super+A) and print its name
"""
import json
import os
import shutil
import subprocess
import sys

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


def collect_state(pactl=None):
    """Snapshot of outputs, inputs and application streams."""
    rc, _, err = run_pactl(["info"], pactl=pactl)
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

    default_sink = _default_name("sink", pactl=pactl)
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

    sinks = load("sinks", "sink", default_sink)
    sources = load("sources", "source", default_source)
    streams = load("sink-inputs", "stream")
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
    app = SoundWindow(dg, Gtk, Gdk, anchor=anchor)
    app.show_all()
    Gtk.main()
    return 0


class SoundWindow:
    def __init__(self, dg, Gtk, Gdk, anchor=None):
        self.dg, self.Gtk = dg, Gtk
        self.state = None
        self._suppress = False
        title = "Sound"
        if anchor:
            self.win = dg.open_settings_window(title, 440, 620, subtitle="Loading…",
                                               anchor=anchor, app_id="sound")
        else:
            self.win = dg.SettingsWindow(title, 720, 640, subtitle="Loading…")
        self.win.add_header_button("Refresh", self.on_refresh, at_start=True)

        mute_box, self.mute_switch = dg.header_switch("Mute", self.on_mute)
        self.win.header.pack_end(mute_box)

        self.scroll, self.body = dg.scrolled_card_list(self.win)
        self.refresh()

    def show_all(self):
        self.win.show_all()

    def refresh(self, status_after=None, error_after=False):
        self.state = collect_state()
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
        res = set_default_sink(name)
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
    nxt = sinks[(index + 1) % len(sinks)]
    result = set_default_sink(nxt["name"], pactl=pactl)
    if not result["ok"]:
        return False, result["error"] or "Could not switch the audio output"
    # Streams already playing stay on the old output unless they are moved.
    rc, out, _ = run_pactl(["list", "sink-inputs", "short"], pactl=pactl)
    if rc == 0:
        for line in out.splitlines():
            stream = line.split("\t", 1)[0].strip()
            if stream.isdigit():
                run_pactl(["move-sink-input", stream, nxt["name"]], pactl=pactl)
    return True, "Output: " + (nxt.get("description") or nxt["name"])

def main(argv):
    anchor, rest = _take_anchor(argv)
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
