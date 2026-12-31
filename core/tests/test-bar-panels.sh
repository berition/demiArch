#!/usr/bin/env bash
# Tests for the bottom-right bar panels (demiArch #122): GTK3 Sound and Bluetooth apps,
# corner placement from the bar, Settings Hub registration, and mocked pactl / bluetoothctl
# backends. Runs headless with no GTK window and no PipeWire or BlueZ daemon.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
shared=$repo/desktops/shared
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1 cmd=$2
  if eval "$cmd"; then
    printf '  PASS  %s\n' "$name"; passed=$((passed + 1))
  else
    printf '  FAIL  %s\n' "$name"; failed=$((failed + 1))
  fi
}

run_sound_python_tests() {
  PYTHONDONTWRITEBYTECODE=1 python3 - "$shared/hypr/sound.py" "$work" <<'PY'
import importlib.util
import json
import os
import stat
import sys
import unittest

sound_path = sys.argv[1]
work = sys.argv[2]
spec = importlib.util.spec_from_file_location("sound", sound_path)
sound = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sound)


def make_mock(name, body):
    path = os.path.join(work, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/env python3\n" + body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class TestSoundParsing(unittest.TestCase):
    def test_volume_percent_from_channels(self):
        self.assertEqual(
            sound._volume_percent({"front-left": {"value_percent": "40%"},
                                   "front-right": {"value_percent": "50%"}}),
            45,
        )

    def test_short_list(self):
        items = sound.parse_short_list("0\talsa_output.pci\tPipeWire\ts16le\tRUNNING\n", "sink")
        self.assertEqual(items[0]["name"], "alsa_output.pci")

    def test_json_devices_mark_default(self):
        payload = [{
            "index": 1,
            "name": "alsa_output.pci",
            "description": "Speakers",
            "mute": False,
            "volume": {"mono": {"value_percent": "70%"}},
        }]
        items = sound.parse_json_devices(payload, "sink", "alsa_output.pci")
        self.assertTrue(items[0]["default"])
        self.assertEqual(items[0]["volume"], 70)
        self.assertEqual(items[0]["description"], "Speakers")


class TestSoundStateAndActions(unittest.TestCase):
    def test_collect_state_from_json(self):
        mock = make_mock("pactl-json", r'''
import json, sys
args = sys.argv[1:]
if args == ["info"]:
    print("Default Sink: alsa_output.pci")
    print("Default Source: alsa_input.pci")
elif args == ["get-default-sink"]:
    print("alsa_output.pci")
elif args == ["get-default-source"]:
    print("alsa_input.pci")
elif args[:3] == ["-f", "json", "list"] and args[3] == "sinks":
    print(json.dumps([{
        "index": 1, "name": "alsa_output.pci", "description": "Speakers",
        "mute": False, "volume": {"mono": {"value_percent": "55%"}},
    }]))
elif args[:3] == ["-f", "json", "list"] and args[3] == "sources":
    print(json.dumps([{
        "index": 2, "name": "alsa_input.pci", "description": "Mic",
        "mute": False, "volume": {"mono": {"value_percent": "30%"}},
    }]))
elif args[:3] == ["-f", "json", "list"] and args[3] == "sink-inputs":
    print(json.dumps([{
        "index": 9, "mute": False, "volume": {"mono": {"value_percent": "80%"}},
        "properties": {"application.name": "Spotify", "media.name": "Playback"},
    }]))
''')
        state = sound.collect_state(pactl=mock)
        self.assertTrue(state["available"])
        self.assertEqual(state["sinks"][0]["description"], "Speakers")
        self.assertTrue(state["sinks"][0]["default"])
        self.assertEqual(state["streams"][0]["name"], "Spotify")

    def test_pactl_missing(self):
        state = sound.collect_state(pactl=os.path.join(work, "no-pactl"))
        self.assertFalse(state["available"])
        self.assertIn("not installed", state["error"])

    def test_actions_record_safe_argv(self):
        log = os.path.join(work, "pactl-calls.jsonl")
        mock = make_mock("pactl-log", f'''
import json, sys
with open({log!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
''')
        self.assertTrue(sound.set_sink_volume("alsa_output.pci", 40, pactl=mock)["ok"])
        self.assertTrue(sound.set_sink_mute("alsa_output.pci", True, pactl=mock)["ok"])
        self.assertTrue(sound.set_default_sink("alsa_output.hdmi", pactl=mock)["ok"])
        self.assertTrue(sound.set_default_source("alsa_input.pci", pactl=mock)["ok"])
        self.assertTrue(sound.set_stream_volume(9, 25, pactl=mock)["ok"])
        with open(log, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh]
        self.assertEqual(calls[0], ["set-sink-volume", "alsa_output.pci", "40%"])
        self.assertEqual(calls[1], ["set-sink-mute", "alsa_output.pci", "1"])
        self.assertEqual(calls[2], ["set-default-sink", "alsa_output.hdmi"])
        self.assertEqual(calls[3], ["set-default-source", "alsa_input.pci"])
        self.assertEqual(calls[4], ["set-sink-input-volume", "9", "25%"])


suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
result = unittest.TextTestRunner(verbosity=0).run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
PY
}
check "sound backend: pactl JSON/short parsing, default devices, volume and mute actions" \
  run_sound_python_tests

mkdir -p "$work/bluetooth-sysfs/hci0"
export DEMIARCH_BLUETOOTH_SYSFS="$work/bluetooth-sysfs"

run_bluetooth_python_tests() {
  PYTHONDONTWRITEBYTECODE=1 python3 - "$shared/hypr/bluetooth.py" "$work" <<'PY'
import importlib.util
import json
import os
import stat
import sys
import unittest

bt_path = sys.argv[1]
work = sys.argv[2]
spec = importlib.util.spec_from_file_location("bluetooth_app", bt_path)
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)


def make_mock(name, body):
    path = os.path.join(work, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/env python3\n" + body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class TestBluetoothParsing(unittest.TestCase):
    def test_parse_show(self):
        info = bt.parse_show("\n".join([
            "Controller AA:BB:CC:DD:EE:FF (public)",
            "	Name: demiArch",
            "	Powered: yes",
            "	Discoverable: no",
            "	Pairable: yes",
            "	Discovering: no",
        ]))
        self.assertTrue(info["available"])
        self.assertTrue(info["powered"])
        self.assertEqual(info["address"], "AA:BB:CC:DD:EE:FF")
        self.assertEqual(info["name"], "demiArch")

    def test_parse_devices_sorts_connected_first(self):
        raw = "\n".join([
            "Device 11:22:33:44:55:66 Headphones",
            "Device AA:BB:CC:DD:EE:01 Keyboard",
            "Device AA:BB:CC:DD:EE:02 Mouse",
        ])
        devices = bt.parse_devices(
            raw,
            paired={"11:22:33:44:55:66", "AA:BB:CC:DD:EE:01"},
            connected={"11:22:33:44:55:66"},
        )
        self.assertEqual([d["name"] for d in devices], ["Headphones", "Keyboard", "Mouse"])
        self.assertTrue(devices[0]["connected"])
        self.assertTrue(devices[1]["paired"])
        self.assertFalse(devices[2]["paired"])


class TestBluetoothStateAndActions(unittest.TestCase):
    def test_collect_state(self):
        mock = make_mock("bluetoothctl-state", r'''
import sys
args = sys.argv[1:]
if args == ["show"]:
    print("Controller AA:BB:CC:DD:EE:FF (public)")
    print("	Name: Desk")
    print("	Powered: yes")
    print("	Discoverable: no")
    print("	Pairable: yes")
    print("	Discovering: no")
elif args == ["devices"]:
    print("Device 11:22:33:44:55:66 Headphones")
    print("Device AA:BB:CC:DD:EE:02 Mouse")
elif args == ["devices", "Paired"]:
    print("Device 11:22:33:44:55:66 Headphones")
elif args == ["devices", "Connected"]:
    print("Device 11:22:33:44:55:66 Headphones")
''')
        state = bt.collect_state(ctl=mock)
        self.assertTrue(state["available"])
        self.assertTrue(state["adapter"]["powered"])
        self.assertEqual(len(state["devices"]), 2)
        self.assertTrue(state["devices"][0]["connected"])

    def test_missing_bluetoothctl(self):
        state = bt.collect_state(ctl=os.path.join(work, "no-bluetoothctl"))
        self.assertFalse(state["available"])
        self.assertIn("not installed", state["error"])

    def test_actions_record_safe_argv(self):
        log = os.path.join(work, "bt-calls.jsonl")
        mock = make_mock("bluetoothctl-log", f'''
import json, sys
with open({log!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
''')
        self.assertTrue(bt.set_powered(True, ctl=mock)["ok"])
        self.assertTrue(bt.connect_device("11:22:33:44:55:66", ctl=mock)["ok"])
        self.assertTrue(bt.disconnect_device("11:22:33:44:55:66", ctl=mock)["ok"])
        self.assertTrue(bt.remove_device("11:22:33:44:55:66", ctl=mock)["ok"])
        with open(log, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh]
        self.assertEqual(calls[0], ["power", "on"])
        self.assertEqual(calls[1], ["connect", "11:22:33:44:55:66"])
        self.assertEqual(calls[2], ["disconnect", "11:22:33:44:55:66"])
        self.assertEqual(calls[3], ["remove", "11:22:33:44:55:66"])


suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
result = unittest.TextTestRunner(verbosity=0).run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
PY
}
check "bluetooth backend: adapter/device parsing, mocked state, pair/connect/forget argv" \
  run_bluetooth_python_tests

check_cli_dumps() {
  local bin=$work/cli-bin
  mkdir -p "$bin"
  cat > "$bin/pactl" <<'MOCK'
#!/usr/bin/env bash
case "$*" in
  info) printf 'Default Sink: sink0\nDefault Source: source0\n' ;;
  get-default-sink) echo sink0 ;;
  get-default-source) echo source0 ;;
  "-f json list sinks") echo '[{"index":1,"name":"sink0","description":"Speakers","mute":false,"volume":{"mono":{"value_percent":"40%"}}}]' ;;
  "-f json list sources") echo '[{"index":2,"name":"source0","description":"Mic","mute":false,"volume":{"mono":{"value_percent":"20%"}}}]' ;;
  "-f json list sink-inputs") echo '[]' ;;
esac
MOCK
  cat > "$bin/bluetoothctl" <<'MOCK'
#!/usr/bin/env bash
case "$*" in
  show)
    printf 'Controller AA:BB:CC:DD:EE:FF (public)\n\tName: Desk\n\tPowered: yes\n\tDiscoverable: no\n\tPairable: yes\n\tDiscovering: no\n'
    ;;
  devices) echo "Device 11:22:33:44:55:66 Headphones" ;;
  "devices Paired") echo "Device 11:22:33:44:55:66 Headphones" ;;
  "devices Connected") ;;
esac
MOCK
  chmod +x "$bin/pactl" "$bin/bluetoothctl"
  local sound_out bt_out
  sound_out=$(PATH=$bin:$PATH PYTHONDONTWRITEBYTECODE=1 bash "$shared/hypr/sound.sh" --dump) || return 1
  bt_out=$(PATH=$bin:$PATH PYTHONDONTWRITEBYTECODE=1 bash "$shared/hypr/bluetooth.sh" --dump) || return 1
  python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["available"] and d["sinks"][0]["volume"]==40' "$sound_out" || return 1
  python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["available"] and d["devices"][0]["paired"]' "$bt_out"
}
check "wrappers: sound.sh --dump and bluetooth.sh --dump print JSON state" \
  check_cli_dumps

check "bar: sound, network and bluetooth open GTK corner panels, not pavucontrol, bluetui or Ghostty" \
  'bar=$shared/hypr/demiarch-bar.py
grep -qF "[os.path.join(config_home(), \"hypr\", \"sound.sh\"), \"--anchor\", \"southeast\"]" "$bar" &&
grep -qF "os.path.join(config_home(), \"hypr\", \"network-manager.sh\")," "$bar" &&
grep -qF "[os.path.join(config_home(), \"hypr\", \"bluetooth.sh\"), \"--anchor\", \"southeast\"]" "$bar" &&
! grep -Eq "pavucontrol|bluetui|ghostty --class=org.demiarch.float -e bluetui" "$bar"'

check "settings-apps: Sound and Bluetooth are registered like Network Manager" \
  'desktop-file-validate "$shared/settings-apps/demiarch-sound.desktop" && desktop-file-validate "$shared/settings-apps/demiarch-bluetooth.desktop" && grep -q "^X-demiArch-Action=sound.sh$" "$shared/settings-apps/demiarch-sound.desktop" && grep -q "^X-demiArch-Action=bluetooth.sh$" "$shared/settings-apps/demiarch-bluetooth.desktop"'

check "hub launch stays a floating window: settings.sh launch does not pass --anchor" \
  'grep -q "X-demiArch-Action=sound.sh" "$shared/settings-apps/demiarch-sound.desktop" && ! grep -q -- "--anchor" "$shared/settings-apps/demiarch-sound.desktop" "$shared/settings-apps/demiarch-bluetooth.desktop" "$shared/settings-apps/demiarch-network-manager.desktop"'

check "profiles: sound, bluetooth, bar-panel and gtk helper linked in both floating and tiling" \
  'for d in floating tiling; do
    for f in sound.sh sound.py bluetooth.sh bluetooth.py bar-panel.sh demiarch_gtk.py network-manager.sh network-manager.py; do
      grep -q "shared/hypr/$f:hypr/$f" "$repo/desktops/$d/profile.conf" || exit 1
    done
  done'

check "packages: pavucontrol and bluetui are no longer installed for the bar" \
  '! grep -q pavucontrol "$repo/packages/waybar.conf" && ! grep -q bluetui "$repo/packages/bluetooth.conf"'

check "corner panel helper: floating popup class, no CSS pill border, hold-open for typing" \
  'grep -q "class CornerPanelWindow" "$shared/hypr/demiarch_gtk.py" && grep -q "def panel_window_class" "$shared/hypr/demiarch_gtk.py" && ! grep -q "border-radius: 7px 0 0 0" "$shared/hypr/demiarch_gtk.py" && ! grep -q "LayerShell.init_for_window(self)" "$shared/hypr/demiarch_gtk.py" && grep -q "set_hold_open" "$shared/hypr/demiarch_gtk.py" && grep -q "set_hold_open" "$shared/hypr/network-manager.py" && grep -q "set_hold_open" "$shared/hypr/bluetooth.py"'

check_forget_holds_panel() {
  PYTHONDONTWRITEBYTECODE=1 python3 - "$shared/hypr/network-manager.py" "$shared/hypr/bluetooth.py" "$shared/hypr/sound.py" "$shared/hypr/demiarch_gtk.py" <<'PY'
import ast
import sys

nm_path, bt_path, sound_path, gtk_path = sys.argv[1:]

def function_source(path, name):
    text = open(path, encoding="utf-8").read()
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(text, node) or ""
    raise AssertionError(f"{path}: missing {name}")

forget = function_source(nm_path, "_confirm_forget")
assert "_hold_open(True)" in forget, "Forget confirmation must hold the corner panel open"
assert "dialog.run()" in forget
assert forget.index("_hold_open(True)") < forget.index("dialog.run()"), \
    "hold-open must be set before the Forget dialog takes focus"
assert "_hold_open(False)" in forget, "Forget confirmation must release hold-open afterwards"

for path, name in (
    (nm_path, "_prompt_wifi_password"),
    (nm_path, "_prompt_edit_profile"),
    (bt_path, "_prompt_pin"),
):
    src = function_source(path, name)
    hold = "_hold_open(True)" if path == nm_path else "_hold(True)"
    assert hold in src, f"{name} must hold the corner panel open"
    assert src.index(hold) < src.index("dialog.run()")

sound = open(sound_path, encoding="utf-8").read()
assert "Gtk.Dialog" not in sound and "dialog.run()" not in sound

gtk = open(gtk_path, encoding="utf-8").read()
assert "timeout_add(120, self._close_if_still_unfocused)" in gtk
assert "if self.hold_open:" in gtk
PY
}
check "forget confirmation: holds the corner panel open while the modal dialog has focus" \
  check_forget_holds_panel

check "toggle: bar launchers source bar-panel.sh so the same button closes the panel" \
  'grep -q "bar-panel.sh" "$shared/hypr/sound.sh" && grep -q "bar-panel.sh" "$shared/hypr/bluetooth.sh" && grep -q "bar-panel.sh" "$shared/hypr/network-manager.sh" && grep -q "bar_panel_toggle" "$shared/hypr/bar-panel.sh"'

check_toggle() {
  local runtime=$work/run
  mkdir -p "$runtime"
  # A fake panel process that stays up until killed.
  sleep 30 &
  local pid=$!
  printf 'sound %s\n' "$pid" > "$runtime/demiarch-bar-panel.$(id -u)"
  XDG_RUNTIME_DIR=$runtime bash -c 'source "$1"; bar_panel_toggle sound' _ "$shared/hypr/bar-panel.sh"
  local rc=$?
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    return 1
  fi
  wait "$pid" 2>/dev/null || true
  [[ $rc == 0 ]]
}
check "toggle: pressing the same bar panel button closes the running panel" \
  check_toggle

check "keyboard: Super+Alt+A opens the GTK Sound window, not pavucontrol" \
  'grep -qF "SUPER + ALT + A" "$shared/hypr/binds.lua" && grep -qF "sound.sh" "$shared/hypr/binds.lua" && ! grep -q pavucontrol "$shared/hypr/binds.lua"'

check "syntax & lint: Python compiles and ShellCheck is clean" \
  'python3 -c "import py_compile, sys
for src, dst in zip(sys.argv[1:4], sys.argv[4:]):
    py_compile.compile(src, cfile=dst, doraise=True)" \
    "$shared/hypr/sound.py" "$shared/hypr/bluetooth.py" "$shared/hypr/demiarch_gtk.py" \
    "$work/sound.pyc" "$work/bt.pyc" "$work/gtk.pyc" &&
   shellcheck -S warning "$shared/hypr/sound.sh" "$shared/hypr/bluetooth.sh" "$shared/hypr/bar-panel.sh" "$shared/hypr/network-manager.sh" "$here/test-bar-panels.sh"'

check "gtk-layer-shell is preloaded with RTLD_GLOBAL before gi / Gtk / Gdk imports" \
  'python3 - "$shared/hypr/demiarch_gtk.py" "$shared/hypr/calendar-panel.py" "$shared/hypr/loading.py" "$shared/hypr/demiarch-bar.py" <<'"'"'PY'"'"'
import ast, sys

def call_name(node):
    f = node.func
    if isinstance(f, ast.Attribute):
        return f.attr
    return getattr(f, "id", "")

for path in sys.argv[1:]:
    tree = ast.parse(open(path, encoding="utf-8").read())
    preload_lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and call_name(node) == "CDLL":
            names = [a.value for a in node.args if isinstance(a, ast.Constant)]
            glob = any(k.arg == "mode" and isinstance(k.value, ast.Attribute)
                       and k.value.attr == "RTLD_GLOBAL" for k in node.keywords)
            # The library name may be a literal or a loop variable.
            if glob and "libgtk-layer-shell.so" in open(path, encoding="utf-8").read():
                preload_lines.append(node.lineno)
    gi_lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == "gi" or a.name.startswith("gi.") for a in node.names):
            gi_lines.append(node.lineno)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("gi"):
            gi_lines.append(node.lineno)
    assert preload_lines, f"{path}: no ctypes.CDLL(libgtk-layer-shell, RTLD_GLOBAL)"
    assert gi_lines, f"{path}: no gi import found"
    assert min(preload_lines) < min(gi_lines), (
        f"{path}: preload at line {min(preload_lines)} is after gi import at line {min(gi_lines)}")
PY'

check_layer_shell_loaded_on_import() {
  local f
  for f in demiarch_gtk calendar-panel loading demiarch-bar; do
    PYTHONDONTWRITEBYTECODE=1 python3 - "$shared/hypr/$f.py" <<'PY' || return 1
import importlib.util, sys
path = sys.argv[1]
spec = importlib.util.spec_from_file_location("ls_probe", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
loaded = [l for l in open("/proc/self/maps") if "libgtk-layer-shell" in l]
if not loaded:
    raise SystemExit(f"{path}: libgtk-layer-shell not loaded after import")
PY
  done
}

if python3 -c 'import ctypes; ctypes.CDLL("libgtk-layer-shell.so.0")' 2>/dev/null; then
  check "importing each layer-shell consumer loads libgtk-layer-shell before any GtkLayerShell call" \
    check_layer_shell_loaded_on_import
else
  echo "  SKIP  libgtk-layer-shell is not installed; runtime preload check skipped"
fi

check_corner_panel_height() {
  local runtime=$work/corner-height
  mkdir -p "$runtime"
  # A tall screen so content can grow past the old fixed 620/640px cap (#247).
  PYTHONDONTWRITEBYTECODE=1 XDG_RUNTIME_DIR=$runtime timeout 120 \
    xvfb-run -a -s '-screen 0 1280x1024x24' python3 - \
    "$shared/hypr" <<'PY'
import importlib.util
import os
import sys
import time

here = sys.argv[1]
sys.path.insert(0, here)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

dg.init(dg.PANEL_CLASS)


def load(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), os.path.join(here, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pump(seconds=0.4):
    # Process idle handlers too: refits and async renders run from idle callbacks.
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def args_for(name):
    if name == "bluetooth":
        return (dg, Gtk, GLib)
    if name == "network-manager":
        return (dg, Gtk, Gdk, GLib)
    return (dg, Gtk, Gdk)


def add_rows(app, count, height=60):
    rows = []
    for i in range(count):
        row = Gtk.Button(label=f"row {i}")
        row.set_size_request(-1, height)
        app.body.pack_start(row, False, False, 0)
        row.show_all()
        rows.append(row)
    return rows


def remove_rows(app, rows):
    for row in rows:
        app.body.remove(row)


screen_h = Gdk.Screen.get_default().get_height()
avail = screen_h - 2 * dg.BAR_HEIGHT - 2 * dg.PANEL_CORNER_GAP - 2 * dg.PANEL_DEFAULT_BORDER
assert avail > 640, f"test screen is too short: available height {avail}"

# Corner widths after open_settings_window caps width at 460. Height follows the
# content up to the active monitor's available height (#247).
panels = (
    ("sound", "SoundWindow", 440, 620),
    ("network-manager", "NetworkManagerWindow", 460, 640),
    ("bluetooth", "BluetoothWindow", 440, 620),
)

for name, cls_name, want_w, old_h in panels:
    cls = getattr(load(name), cls_name)
    args = args_for(name)

    app = cls(*args, anchor="southeast")
    win = app.win
    assert isinstance(win, dg.CornerPanelWindow), f"{name}: anchored launch is not a corner panel"
    win.show_all()
    pump(0.8)
    # gtk-layer-shell sizes the surface from the size request. xvfb is X11, so
    # layer-shell is not active, but the request is what the Wayland surface uses.
    req = tuple(win.get_size_request())
    size = tuple(win.get_size())
    compact_h = size[1]
    child_nat = win.get_child().get_preferred_height()[1]
    early = dg.PANEL_EARLY_SIZES.get(name)
    if early:
        want_w = early[0]
    border_px = int(round(dg.tooltip_border_settings().get("border_size", 3)))
    want_outer_w = want_w + 2 * max(0, border_px)
    assert req[0] == want_outer_w, f"{name}: width request {req}, expected {want_outer_w}"
    assert size[0] == want_outer_w, f"{name}: width {size[0]}, expected {want_outer_w}"
    if early:
        # Network opens at its final size so the compositor can place that rect.
        assert size[1] >= early[1], f"{name}: opened at {size}, expected at least {early}"
        win.destroy()
        continue
    # (a) compact content stays compact, and the panel still does not collapse (#225).
    assert compact_h < old_h - 200, (
        f"{name}: compact panel height {compact_h} is not well below the old {old_h}")
    assert compact_h >= 80, f"{name}: compact panel collapsed to {compact_h}"
    assert req[1] == compact_h, f"{name}: size request {req} does not match height {compact_h}"
    assert compact_h == child_nat, (
        f"{name}: compact panel height {compact_h} does not fit its content {child_nat}")
    assert win.get_allocation().height == compact_h, (
        f"{name}: allocated height {win.get_allocation().height} != {compact_h}")

    # (c) rows added after opening grow the panel past the old fixed cap.
    rows = add_rows(app, 8)
    pump()
    grown_h = win.get_size()[1]
    assert grown_h > old_h, (
        f"{name}: panel stayed at {grown_h} after rows were added (old cap {old_h})")
    assert grown_h > compact_h, f"{name}: panel did not grow from {compact_h}"
    assert grown_h <= avail, f"{name}: panel height {grown_h} exceeds available {avail}"
    assert tuple(win.get_size_request()) == (want_outer_w, grown_h), (
        f"{name}: size request {tuple(win.get_size_request())} does not match grown height {grown_h}")
    assert grown_h == win.get_child().get_preferred_height()[1], (
        f"{name}: grown panel height {grown_h} does not fit its content")

    # (d) content taller than the list cap stops at min(available height, 720) and scrolls.
    rows += add_rows(app, 30)
    pump()
    capped_h = win.get_size()[1]
    cap = min(avail, dg.PANEL_LIST_MAX_HEIGHT)
    assert capped_h == cap, (
        f"{name}: tall panel height {capped_h}, expected cap {cap}")
    assert tuple(win.get_size_request()) == (want_outer_w, cap), (
        f"{name}: capped size request {tuple(win.get_size_request())}, expected {(want_outer_w, cap)}")
    vadj = app.scroll.get_vadjustment()
    assert vadj.get_upper() > vadj.get_page_size() + 1, (
        f"{name}: tall content does not scroll (upper {vadj.get_upper()}, page {vadj.get_page_size()})")
    assert app.scroll.get_max_content_height() > 0, f"{name}: scrolled body was not capped"

    # Removing rows shrinks the panel back: first below the cap, then to compact.
    remove_rows(app, rows[8:])
    pump()
    back_h = win.get_size()[1]
    assert back_h == grown_h, f"{name}: panel height {back_h} did not return to {grown_h}"
    remove_rows(app, rows[:8])
    pump()
    shrunk_h = win.get_size()[1]
    assert shrunk_h == compact_h, (
        f"{name}: panel height {shrunk_h} did not shrink back to compact {compact_h}")
    assert tuple(win.get_size_request()) == (want_outer_w, compact_h), (
        f"{name}: size request {tuple(win.get_size_request())} did not shrink back")
    assert app.scroll.get_max_content_height() == -1, f"{name}: scrolled body stayed capped"
    win.hide()

    # (b) content that is already tall before opening grows past the old cap on open.
    app = cls(*args, anchor="southeast")
    win = app.win
    pump(0.8)  # let the asynchronous first refresh render before adding rows
    add_rows(app, 8)
    win.show_all()
    pump(0.8)
    open_h = win.get_size()[1]
    assert old_h < open_h <= avail, (
        f"{name}: panel opened at {open_h}, expected between {old_h} and {avail}")
    win.hide()

    # (e) floating windows are unaffected.
    floating = cls(*args, anchor=None)
    fwin = floating.win
    assert isinstance(fwin, dg.SettingsWindow), f"{name}: unanchored launch is not a floating window"
    assert not isinstance(fwin, dg.CornerPanelWindow)
    assert tuple(fwin.get_size_request()) == (-1, -1), (
        f"{name}: floating window gained a size request {tuple(fwin.get_size_request())}")
    fwin.show_all()
    pump(0.8)
    fsize = tuple(fwin.get_size())
    add_rows(floating, 30)
    pump()
    assert tuple(fwin.get_size()) == fsize, (
        f"{name}: floating window resized from {fsize} to {tuple(fwin.get_size())}")
    assert tuple(fwin.get_size_request()) == (-1, -1), (
        f"{name}: floating window gained a size request {tuple(fwin.get_size_request())}")
    fpref = tuple(fwin.get_preferred_height())
    assert fpref[0] < old_h, (
        f"{name}: floating window preferred height {fpref} was forced to the corner size")
    fwin.hide()

print("corner panel heights ok")
PY
}

if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  check "corner panels: anchored Sound, Network and Bluetooth fit their content up to the screen height (#225, #247)" \
    check_corner_panel_height
else
  echo "  SKIP  xvfb-run or GTK3 is missing; anchored corner panel height was not checked"
fi

# Super+A runs sound.sh cycle-output, which switches to the next sink and moves playback (#385).
cycle_output_next_sink() {
  local bin=$work/cycle-bin state=$work/cycle-state out
  mkdir -p "$bin" "$state"
  printf 'sink0\n' > "$state/default"
  cat > "$bin/pactl" <<'MOCK'
#!/usr/bin/env bash
state=${CYCLE_STATE:?}
printf '%s\n' "$*" >> "$state/log"
case "$*" in
  info) printf 'Default Sink: %s\nDefault Source: source0\n' "$(cat "$state/default")" ;;
  get-default-sink) cat "$state/default" ;;
  get-default-source) echo source0 ;;
  "-f json list sinks")
    printf '%s\n' '[{"index":1,"name":"sink0","description":"Speakers","mute":false,"volume":{"mono":{"value_percent":"40%"}}},{"index":2,"name":"sink1","description":"Headphones","mute":false,"volume":{"mono":{"value_percent":"40%"}}}]' ;;
  "-f json list sources") echo '[]' ;;
  "-f json list sink-inputs") echo '[]' ;;
  "list sink-inputs short") printf '7\t1\tprotocol\tfloat32le\tRUNNING\n' ;;
  set-default-sink\ *) printf '%s\n' "$2" > "$state/default" ;;
  move-sink-input\ *) ;;
  *) exit 1 ;;
esac
MOCK
  chmod +x "$bin/pactl"
  : > "$state/log"
  out=$(PATH=$bin:$PATH CYCLE_STATE=$state PYTHONDONTWRITEBYTECODE=1 bash "$shared/hypr/sound.sh" cycle-output) || return 1
  [[ $out == 'Output: Headphones' && $(cat "$state/default") == sink1 ]] || { echo "  first: $out / $(cat "$state/default")"; return 1; }
  grep -qx 'move-sink-input 7 sink1' "$state/log" || { echo "  streams not moved"; cat "$state/log"; return 1; }
  out=$(PATH=$bin:$PATH CYCLE_STATE=$state PYTHONDONTWRITEBYTECODE=1 bash "$shared/hypr/sound.sh" cycle-output) || return 1
  [[ $out == 'Output: Speakers' && $(cat "$state/default") == sink0 ]] || { echo "  wrap: $out / $(cat "$state/default")"; return 1; }
}
check "Super+A: sound.sh cycle-output switches to the next output, moves playback, and wraps (#385)" \
  cycle_output_next_sink

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
