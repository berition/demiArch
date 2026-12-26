#!/usr/bin/env bash
# Calendar and clock panel opened by clicking the Waybar clock (demiArch #123):
# native GTK3 panel on demiarch_gtk.py, locale date order and first weekday (#49),
# live matugen colors (#120), toggle on a second clock click, and profile links.
set -uo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(dirname "$here")
shared=$repo/desktops/shared
panel=$shared/hypr/calendar-panel.py
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1 cmd=$2
  if eval "$cmd"; then
    printf 'ok   calendar: %s\n' "$name"
    passed=$((passed + 1))
  else
    printf 'FAIL calendar: %s\n' "$name"
    failed=$((failed + 1))
  fi
}

dump() {
  env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_LOCALE_CONF=$work/none "$@" \
    python3 "$panel" --dump --now 2026-12-24T15:04:00 --month 2026-12
}

field() {
  python3 -c 'import json,sys; d=json.load(sys.stdin); v=d'"$1"';
print(v if not isinstance(v, list) else " ".join(v))'
}

printf 'LANG=en_US.UTF-8\n' > "$work/us.conf"

check "python compiles" \
  'python3 -m py_compile "$panel" && rm -rf "$shared/hypr/__pycache__"'
check "uses the shared demiArch GTK helper" \
  'grep -q "import demiarch_gtk" "$panel" && grep -q "dg.init" "$panel"'
check "the bar's clock cards open the panel" \
  '[[ $(grep -cF calendar-panel.py "$shared/hypr/demiarch-bar.py") -eq 2 ]]'
check "both clock cards (#282) open the panel on click" \
  '[[ $(grep -cF calendar-panel.py "$shared/hypr/demiarch-bar.py") -eq 2 ]]'

for d in floating tiling; do
  check "$d profile links calendar-panel.py" \
    'grep -q "shared/hypr/calendar-panel.py:hypr/calendar-panel.py" "$repo/desktops/'"$d"'/profile.conf"'
done
check "panel is executable" '[[ -x $panel ]]'
check "helper stylesheet includes the calendar card" \
  'grep -q "demiarch-calendar" "$shared/hypr/demiarch_gtk.py" && grep -q "watch_colors" "$shared/hypr/demiarch_gtk.py"'

# Locale: date order, 12/24 hour time and first weekday follow LC_TIME the same way as #49.
us=$(dump LANG=en_US.UTF-8)
gb=$(dump LANG=en_GB.UTF-8)
de=$(dump LANG=de_DE.UTF-8)
none=$(dump)
c_loc=$(dump LANG=C.UTF-8)
# Used by the checks below; keep the names visible to shellcheck.
: "$us" "$gb" "$de" "$none" "$c_loc"

check "en_US date is month first" '[[ $(field "[\"date_order\"]" <<< "$us") == month ]]'
check "en_US time is 12 hour" '[[ $(field "[\"hour_12\"]" <<< "$us") == True ]]'
check "en_US week starts on Sunday" '[[ $(field "[\"first_weekday\"]" <<< "$us") == 1 && $(field "[\"weekdays\"]" <<< "$us") == "Sun Mon Tue Wed Thu Fri Sat" ]]'
check "en_US header uses month-first date and 12 hour time" \
  '[[ $(field "[\"date\"]" <<< "$us") == "Thu, Dec 24, 2026" && $(field "[\"time\"]" <<< "$us") == "3:04 PM" ]]'
check "en_US December 2026 grid starts on Sunday 29 November" \
  'python3 -c "import json,sys; g=json.load(sys.stdin)[\"grid\"][0]; assert [c[\"day\"] for c in g]==[29,30,1,2,3,4,5], g"' <<< "$us"

check "en_GB date is day first" '[[ $(field "[\"date_order\"]" <<< "$gb") == day ]]'
check "en_GB time is 24 hour" '[[ $(field "[\"hour_12\"]" <<< "$gb") == False ]]'
check "en_GB week starts on Monday" '[[ $(field "[\"first_weekday\"]" <<< "$gb") == 2 && $(field "[\"weekdays\"]" <<< "$gb") == "Mon Tue Wed Thu Fri Sat Sun" ]]'
check "en_GB header uses day-first date and 24 hour time" \
  '[[ $(field "[\"date\"]" <<< "$gb") == "Thu 24 Dec 2026" && $(field "[\"time\"]" <<< "$gb") == "15:04" ]]'
check "en_GB December 2026 grid starts on Monday 30 November" \
  'python3 -c "import json,sys; g=json.load(sys.stdin)[\"grid\"][0]; assert [c[\"day\"] for c in g]==[30,1,2,3,4,5,6], g"' <<< "$gb"

# de_DE can only be tested where that locale is generated (the panel checks locale -a the same
# way); otherwise LANG=de_DE.UTF-8 falls back to the C locale and the panel shows English names.
if locale -a 2>/dev/null | grep -qiE '^de_DE.?utf-?8$'; then
  check "de_DE week starts on Monday with German weekday names" \
    '[[ $(field "[\"first_weekday\"]" <<< "$de") == 2 && $(field "[\"weekdays\"]" <<< "$de") == "Mo Di Mi Do Fr Sa So" ]]'
else
  echo "skip calendar: de_DE locale is not installed here; German weekday check skipped"
fi
check "LC_TIME overrides LANG" \
  '[[ $(field "[\"date_order\"]" <<< "$(dump LC_TIME=en_US.UTF-8 LANG=en_GB.UTF-8)") == month ]]'
check "no locale keeps the shipped day-first 24 hour clock" \
  '[[ $(field "[\"date_order\"]" <<< "$none") == day && $(field "[\"hour_12\"]" <<< "$none") == False && $(field "[\"time\"]" <<< "$none") == "15:04" ]]'
check "C locale keeps the shipped day-first 24 hour clock" \
  '[[ $(field "[\"date_order\"]" <<< "$c_loc") == day && $(field "[\"first_weekday\"]" <<< "$c_loc") == 2 ]]'
check "LANG from locale.conf when the environment is empty" \
  '[[ $(field "[\"date_order\"]" <<< "$(env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_LOCALE_CONF=$work/us.conf python3 "$panel" --dump --now 2026-12-24T15:04:00)") == month ]]'

# Toggle: a second click while the panel is open closes it.
check "toggle helpers close a live panel instead of opening another" \
  'python3 - "$panel" "$work" <<"PY"
import importlib.util, os, sys, time, subprocess, signal
spec = importlib.util.spec_from_file_location("calendar_panel", sys.argv[1])
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)
directory = os.path.join(sys.argv[2], "runtime")
os.makedirs(directory, exist_ok=True)
# Fake a live panel process whose cmdline contains calendar-panel.py.
proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "calendar-panel.py"])
try:
    with open(os.path.join(directory, "panel.pid"), "w", encoding="utf-8") as fh:
        fh.write("%d\n" % proc.pid)
    assert cp.panel_is_alive(proc.pid), "fake panel should look alive"
    assert cp.claim_panel(directory) == "toggle"
    proc.wait(timeout=2)
    assert proc.returncode is not None
    assert not os.path.exists(os.path.join(directory, "panel.pid"))
finally:
    if proc.poll() is None:
        proc.send_signal(signal.SIGKILL)
        proc.wait()
PY'

if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  mkdir -p "$work/home/.config/waybar"
  cat > "$work/home/.config/waybar/colors.css" <<'CSS'
@define-color surface #131318;
@define-color container #1f1f25;
@define-color text #e4e1e9;
@define-color muted #918f9a;
@define-color primary #c1c1ff;
@define-color tertiary #e9b9d3;
@define-color urgent #ffb4ab;
CSS
  check "GTK panel shows locale weekdays and recolors live from matugen" \
    'env -u LC_ALL -u LC_TIME LANG=en_GB.UTF-8 XDG_CONFIG_HOME='"$work"'/home/.config HOME='"$work"'/home xvfb-run -a python3 - "'"$panel"'" "'"$shared"'/hypr" "'"$work"'/home/.config/waybar/colors.css" <<"PY"
import importlib.util, os, sys
panel_path, hypr, colors_file = sys.argv[1:4]
sys.path.insert(0, hypr)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

spec = importlib.util.spec_from_file_location("calendar_panel", panel_path)
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)

def bg_hex(widget):
    rgba = widget.get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
    return "#{:02x}{:02x}{:02x}".format(
        int(round(rgba.red * 255)), int(round(rgba.green * 255)), int(round(rgba.blue * 255)))

dg.init(cp.APP_CLASS)
import datetime
# Pin "now" to Thursday 24 December 2026, the date the header check below expects.
app = cp.CalendarPanel(dg, Gtk, GLib, Gdk, now=datetime.datetime(2026, 12, 24, 15, 4))
app.show()
card = app.panel.get_child()
weekdays = [app.week_row.get_child_at(i, 0).get_text() for i in range(7)]
assert weekdays == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], weekdays
assert app.date_label.get_text().startswith("Thu 24 Dec"), app.date_label.get_text()
assert bg_hex(card) == "#131318", bg_hex(card)

with open(colors_file, "w", encoding="utf-8") as fh:
    fh.write("@define-color surface #223344;\n@define-color container #334455;\n")
    fh.write("@define-color text #f0f0f5;\n@define-color muted #8899aa;\n")
    fh.write("@define-color primary #55aaff;\n@define-color tertiary #ff88cc;\n")
    fh.write("@define-color urgent #ff5566;\n")

result = {"ok": False, "err": "timed out"}

def poll():
    if bg_hex(card) == "#223344":
        result["ok"] = True
        result["err"] = None
        Gtk.main_quit()
        return False
    return True

def fail():
    result["err"] = "bg stayed %s" % bg_hex(card)
    Gtk.main_quit()
    return False

GLib.timeout_add(50, poll)
GLib.timeout_add(3000, fail)
Gtk.main()
if not result["ok"]:
    raise SystemExit(result["err"])
PY'
  check "outside click closes the panel and inside click keeps it open" \
    'env -u LC_ALL -u LC_TIME LANG=en_GB.UTF-8 XDG_CONFIG_HOME='"$work"'/home/.config HOME='"$work"'/home xvfb-run -a python3 - "'"$panel"'" "'"$shared"'/hypr" <<"PY"
import importlib.util, sys
panel_path, hypr = sys.argv[1:3]
sys.path.insert(0, hypr)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

spec = importlib.util.spec_from_file_location("calendar_panel", panel_path)
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)

def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()

def send_click(widget, x, y):
    event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
    event.window = widget.get_window()
    event.send_event = True
    event.time = Gtk.get_current_event_time()
    event.x = float(x)
    event.y = float(y)
    event.button = 1
    Gtk.main_do_event(event)
    pump()

def open_panel():
    dg.init(cp.APP_CLASS)
    app = cp.CalendarPanel(dg, Gtk, GLib, Gdk)
    app.win.set_default_size(640, 520)
    app.show()
    pump()
    assert app.panel.get_visible_window() is False
    assert app.panel.get_window() == app.overlay.get_window(), (
        "panel EventBox has no Gdk window of its own")
    return app

# Inside click: a point on the card must leave the panel open.
inside = open_panel()
alloc = inside.panel.get_allocation()
ox, oy = inside.panel.translate_coordinates(inside.overlay, 0, 0)
assert alloc.width > 0 and alloc.height > 0, (alloc.width, alloc.height)
send_click(inside.overlay, ox + alloc.width / 2, oy + alloc.height / 2)
assert inside.win.get_visible(), "inside click closed the panel"
inside.win.hide()
pump()

# Outside click: a point on the overlay beside the card must close the panel.
outside = open_panel()
send_click(outside.overlay, 4, 4)
assert not outside.win.get_visible(), "outside click left the panel open"
PY'
else
  echo "note calendar: GTK3 or xvfb-run is missing; the live panel was not opened"
fi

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
  echo "note calendar: libgtk-layer-shell is not installed; runtime preload check skipped"
fi

if command -v xvfb-run >/dev/null && python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  check "startup outside click before the card is ready keeps the panel open, later outside click closes it" \
    'env -u LC_ALL -u LC_TIME LANG=en_GB.UTF-8 XDG_CONFIG_HOME='"$work"'/home/.config HOME='"$work"'/home xvfb-run -a python3 - '"$panel"' '"$shared"'/hypr <<"PY"
import importlib.util, sys
panel_path, hypr = sys.argv[1:3]
sys.path.insert(0, hypr)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

spec = importlib.util.spec_from_file_location("calendar_panel", panel_path)
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)

class Ev:
    def __init__(self, x, y):
        self.x = float(x)
        self.y = float(y)

def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()

def send_click(widget, x, y):
    event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
    event.window = widget.get_window()
    event.send_event = True
    event.time = Gtk.get_current_event_time()
    event.x = float(x)
    event.y = float(y)
    event.button = 1
    Gtk.main_do_event(event)
    pump()

dg.init(cp.APP_CLASS)
app = cp.CalendarPanel(dg, Gtk, GLib, Gdk)
app.win.set_default_size(640, 520)

# Before the window is mapped, an outside click must not dismiss the panel.
assert app._outside_armed is False, "outside clicks must start disarmed"
app.on_outside(app.overlay, Ev(4, 4))

app.show()
pump()
# Mapped, but pretend the idle arm has not run yet: an outside click is ignored.
app._outside_armed = False
send_click(app.overlay, 4, 4)
assert app.win.get_visible(), "outside click during startup closed the panel"

# An unallocated card is treated as not ready even if armed.
app._outside_armed = True
real_alloc = app.panel.get_allocation
class Zero:
    width = 0
    height = 0
app.panel.get_allocation = lambda: Zero()
app.on_outside(app.overlay, Ev(4, 4))
assert app.win.get_visible(), "outside click before allocation closed the panel"
app.panel.get_allocation = real_alloc

# After startup settles, a real outside click still closes the panel.
ctx = GLib.MainContext.default()
for _ in range(50):
    ctx.iteration(False)
assert app._outside_armed, "outside clicks were not armed after map"
send_click(app.overlay, 4, 4)
assert not app.win.get_visible(), "outside click after startup left the panel open"
PY'
fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
