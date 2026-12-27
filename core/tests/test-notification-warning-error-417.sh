#!/usr/bin/env bash
# ------------------------------------------------------------------------------------------------
# Warning and error notifications (issue #417): they use red text and stay on screen until they
# are dismissed. swaync gives a notification sent with critical urgency the CSS class "critical"
# and, with timeout-critical 0, never expires it. style.css colors the summary, body and time of
# critical notifications with @urgent (matugen's error color), and demiArch's warning and error
# notify-send calls use -u critical while normal notifications stay normal.
#
# The stylesheet is loaded by GTK 4 (which swaync uses) and by GTK 3, under xvfb-run when it is
# available, and the text colors are read back from a widget tree shaped like a swaync
# notification. config-errors.sh runs against a mock hyprctl and notify-send. No Hyprland
# session and no swaync.
#
#   core/tests/test-notification-warning-error-417.sh
# ------------------------------------------------------------------------------------------------
set -uo pipefail

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_dir/.." && pwd)
shared=$repo/desktops/shared
hypr=$shared/hypr
swaync_dir=$shared/swaync

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

# config.json: valid JSON, and critical notifications outlast normal and low ones.
config_timeouts() {
  python3 - "$swaync_dir/config.json" <<'PY'
import json, sys
cfg = json.load(open(sys.argv[1], encoding="utf-8"))
normal, low, critical = cfg["timeout"], cfg["timeout-low"], cfg["timeout-critical"]
assert normal > 0 and low > 0, (normal, low)
# 0 means critical notifications stay on screen until they are dismissed.
assert critical == 0 or critical > max(normal, low), (critical, normal, low)
PY
}
check "config.json is valid JSON and critical notifications stay longer than normal ones" \
  config_timeouts

# colors.css and the matugen template define @urgent from the theme error color.
urgent_color_defined() {
  grep -Eq '^@define-color urgent #[0-9a-fA-F]{6};$' "$swaync_dir/colors.css" &&
    grep -Eq '^@define-color urgent \{\{colors\.error\.default\.hex\}\};$' \
      "$shared/matugen/templates/swaync.css"
}
check "@urgent comes from the default palette and from matugen's error color" urgent_color_defined

cat > "$work/css-colors.py" <<'PY'
import os, shutil, sys
import gi
swaync_dir, version = sys.argv[1], sys.argv[2]
gi.require_version("Gtk", version + ".0")
from gi.repository import Gtk, Gdk, GLib

URGENT = (0xC1, 0xC2, 0xC3)
TEXT = (0xF1, 0xF2, 0xF3)
MUTED = (0x80, 0x81, 0x82)

cfg = os.path.join(os.environ["CSS_WORK"], "gtk" + version)
os.makedirs(cfg, exist_ok=True)
with open(os.path.join(cfg, "colors.css"), "w", encoding="utf-8") as fh:
    fh.write("@define-color surface #010203;\n@define-color container #040506;\n")
    fh.write("@define-color text #f1f2f3;\n@define-color muted #808182;\n")
    fh.write("@define-color primary #a1a2a3;\n@define-color tertiary #b1b2b3;\n")
    fh.write("@define-color urgent #c1c2c3;\n")
open(os.path.join(cfg, "demiarch-panel-offset.css"), "w", encoding="utf-8").close()
shutil.copy(os.path.join(swaync_dir, "style.css"), os.path.join(cfg, "style.css"))

errors = []
provider = Gtk.CssProvider()
provider.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
provider.load_from_path(os.path.join(cfg, "style.css"))
assert not errors, f"GTK {version} CSS parse errors: {errors}"

gtk4 = version == "4"
if gtk4:
    Gtk.init()
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
else:
    Gtk.init_check()
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)

def widget(classes, is_label=False):
    w = Gtk.Label(label="x") if is_label else Gtk.Box()
    for c in classes:
        if gtk4:
            w.add_css_class(c)
        else:
            w.get_style_context().add_class(c)
    return w

def put(parent, child):
    if gtk4:
        parent.append(child) if not isinstance(parent, Gtk.Window) else parent.set_child(child)
    else:
        parent.add(child)
    return child

def rgb(w):
    c = w.get_color() if gtk4 else w.get_style_context().get_color(Gtk.StateFlags.NORMAL)
    return tuple(round(v * 255) for v in (c.red, c.green, c.blue))

def notification(where, urgency):
    top = Gtk.Window()
    if where == "control-center":
        outer = put(put(top, widget(["control-center"])), widget(["control-center-list"]))
    else:
        outer = put(top, widget(["floating-notifications"]))
    node = put(outer, widget(["notification-row"]))
    for classes in (["notification-background"], ["notification", urgency],
                    ["notification-default-action"], ["notification-content"], ["text-box"]):
        node = put(node, widget(classes))
    labels = {name: put(node, widget([name], True)) for name in ("summary", "time", "body")}
    if gtk4:
        top.present()
    else:
        top.show_all()
    for _ in range(20):
        if not GLib.MainContext.default().iteration(False):
            break
    return {name: rgb(w) for name, w in labels.items()}

for where in ("popup", "control-center"):
    crit = notification(where, "critical")
    for name in ("summary", "body", "time"):
        assert crit[name] == URGENT, f"GTK {version} {where} critical {name}: {crit[name]}"
    norm = notification(where, "normal")
    assert norm["summary"] == TEXT and norm["body"] == TEXT, f"GTK {version} {where} normal: {norm}"
    assert norm["time"] == MUTED, f"GTK {version} {where} normal time: {norm['time']}"
print(f"GTK {version}: critical text is @urgent in popups and the control center; normal unchanged")
PY

export CSS_WORK=$work/css
mkdir -p "$CSS_WORK"
runner=()
command -v xvfb-run >/dev/null && runner=(xvfb-run -a)
for version in 4 3; do
  if ! python3 -c "import gi; gi.require_version('Gtk', '$version.0'); from gi.repository import Gtk" \
      >/dev/null 2>&1; then
    echo "  SKIP  GTK $version is not available"
    continue
  fi
  if out=$("${runner[@]}" python3 "$work/css-colors.py" "$swaync_dir" "$version" 2>"$work/css-$version.err"); then
    ok "style.css loads in GTK $version and critical notification text is @urgent ($out)"
  else
    bad "style.css in GTK $version: $out $(grep -v WARNING "$work/css-$version.err" | tail -n 3)"
  fi
done

# Close button on critical notifications (#463). swaync puts the close button in an overlay on
# .notification-background, next to .notification rather than inside it, and gives a group the
# class "critical" when it holds a critical notification. The close button of critical
# notifications and of critical groups uses @urgent, in popups and in the control center.
cat > "$work/css-close.py" <<'PY'
import os, shutil, sys
import gi
swaync_dir, version = sys.argv[1], sys.argv[2]
gi.require_version("Gtk", version + ".0")
from gi.repository import Gtk, Gdk, GLib

URGENT = (0xC1, 0xC2, 0xC3)
TEXT = (0xF1, 0xF2, 0xF3)

cfg = os.path.join(os.environ["CSS_WORK"], "close-gtk" + version)
os.makedirs(cfg, exist_ok=True)
with open(os.path.join(cfg, "colors.css"), "w", encoding="utf-8") as fh:
    fh.write("@define-color surface #010203;\n@define-color container #040506;\n")
    fh.write("@define-color text #f1f2f3;\n@define-color muted #808182;\n")
    fh.write("@define-color primary #a1a2a3;\n@define-color tertiary #b1b2b3;\n")
    fh.write("@define-color urgent #c1c2c3;\n")
open(os.path.join(cfg, "demiarch-panel-offset.css"), "w", encoding="utf-8").close()
shutil.copy(os.path.join(swaync_dir, "style.css"), os.path.join(cfg, "style.css"))

errors = []
provider = Gtk.CssProvider()
provider.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
provider.load_from_path(os.path.join(cfg, "style.css"))
assert not errors, f"GTK {version} CSS parse errors: {errors}"

gtk4 = version == "4"
if gtk4:
    Gtk.init()
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
else:
    Gtk.init_check()
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)

def widget(kind, classes):
    w = {"box": Gtk.Box, "overlay": Gtk.Overlay, "revealer": Gtk.Revealer,
         "button": Gtk.Button}[kind]()
    for c in classes:
        if gtk4:
            w.add_css_class(c)
        else:
            w.get_style_context().add_class(c)
    return w

def put(parent, child, overlay=False):
    if overlay:
        parent.add_overlay(child)
    elif isinstance(parent, Gtk.Overlay):
        parent.set_child(child) if gtk4 else parent.add(child)
    elif gtk4:
        if isinstance(parent, (Gtk.Window, Gtk.Revealer)):
            parent.set_child(child)
        else:
            parent.append(child)
    else:
        parent.add(child)
    return child

windows = []

def close_button(parent, classes=()):
    holder = put(parent, widget("box", list(classes)), overlay=True)
    revealer = put(holder, widget("revealer", []))
    return put(revealer, widget("button", ["close-button", "circular"]))

def notification(where, urgency):
    top = Gtk.Window()
    windows.append(top)
    if where == "control-center":
        outer = put(put(top, widget("box", ["control-center"])),
                    widget("box", ["control-center-list"]))
    else:
        outer = put(top, widget("box", ["floating-notifications"]))
    row = put(outer, widget("box", ["notification-row"]))
    background = put(row, widget("overlay", ["notification-background"]))
    put(background, widget("box", ["notification", urgency]))
    return close_button(background)

def group(critical):
    top = Gtk.Window()
    windows.append(top)
    outer = put(top, widget("box", ["floating-notifications"]))
    g = put(outer, widget("box", ["notification-group", "collapsed"]
                          + (["critical"] if critical else [])))
    overlay = put(g, widget("overlay", []))
    put(overlay, widget("box", []))
    return close_button(overlay, ["notification-group-close-button"])

cases = {}
for where in ("popup", "control-center"):
    for urgency in ("critical", "normal"):
        cases[(where, urgency)] = notification(where, urgency)
for critical in (True, False):
    cases[("group", "critical" if critical else "normal")] = group(critical)

for top in windows:
    if gtk4:
        top.present()
    else:
        top.show_all()
for _ in range(20):
    if not GLib.MainContext.default().iteration(False):
        break

def rgb(w):
    ctx = w.get_style_context()
    c = ctx.get_color() if gtk4 else ctx.get_color(Gtk.StateFlags.NORMAL)
    return tuple(round(v * 255) for v in (c.red, c.green, c.blue))

for (where, urgency), button in cases.items():
    want = URGENT if urgency == "critical" else TEXT
    got = rgb(button)
    assert got == want, f"GTK {version} {where} {urgency} close button: {got}, expected {want}"
print(f"GTK {version}: critical close buttons are @urgent in popups, the control center "
      "and groups; normal close buttons unchanged")
PY

for version in 4 3; do
  if ! python3 -c "import gi; gi.require_version('Gtk', '$version.0'); from gi.repository import Gtk" \
      >/dev/null 2>&1; then
    echo "  SKIP  GTK $version is not available"
    continue
  fi
  if out=$("${runner[@]}" python3 "$work/css-close.py" "$swaync_dir" "$version" 2>"$work/close-$version.err"); then
    ok "style.css loads in GTK $version and critical close buttons are @urgent ($out)"
  else
    bad "critical close buttons in GTK $version: $out $(grep -v WARNING "$work/close-$version.err" | tail -n 3)"
  fi
done

# Hover, active and focus on a critical close button keep the urgent color instead of primary.
critical_close_states() {
  local css=$swaync_dir/style.css state
  for state in hover active focus; do
    grep -Fq ".notification.critical ~ * .close-button:$state" "$css" || return 1
    grep -Fq ".notification-group-close-button .close-button:$state" "$css" || return 1
  done
}
check "critical close button hover, active and focus states use @urgent" critical_close_states

# Hyprland config errors, the example in #417, are sent with critical urgency.
config_errors_critical() {
  local fake=$work/ce
  mkdir -p "$fake/bin" "$fake/run/hypr/testsig"
  printf '#!/usr/bin/env bash\n[[ $1 == configerrors ]] && echo "unknown key foo"\nexit 0\n' > "$fake/bin/hyprctl"
  printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >> "$FAKE/notify-log"\n' > "$fake/bin/notify-send"
  chmod +x "$fake/bin/hyprctl" "$fake/bin/notify-send"
  FAKE=$fake XDG_RUNTIME_DIR=$fake/run HYPRLAND_INSTANCE_SIGNATURE=testsig \
    PATH=$fake/bin:$PATH bash "$hypr/config-errors.sh" check >/dev/null 2>&1
  grep -q -- '-u critical -- Hyprland config error' "$fake/notify-log" &&
    ! grep -q -- '-u normal' "$fake/notify-log"
}
check "config-errors.sh sends Hyprland config errors with -u critical" config_errors_critical

# Other demiArch warning and error notifications use critical urgency.
has() { grep -Fq -- "$2" "$1"; }
check "screenshot.sh: Screenshot failed is critical" \
  has "$hypr/screenshot.sh" 'notify-send -u critical "Screenshot failed"'
check "wallpaper.sh: wallpaper warnings and errors are critical" \
  has "$hypr/wallpaper.sh" 'notify-send -a demiArch -u critical "Wallpaper"'
check "wallpaper-manager.sh: errors are critical" \
  has "$hypr/wallpaper-manager.sh" 'notify-send -a demiArch -u critical "Wallpaper Manager"'
check "network-manager.sh: errors are critical" \
  has "$hypr/network-manager.sh" 'notify-send -a demiArch -u critical "Network Manager"'
check "bluetooth.sh: errors are critical" \
  has "$hypr/bluetooth.sh" 'notify-send -a demiArch -u critical "Bluetooth"'
check "plugins.sh: skipped plugin warnings are critical" \
  has "$hypr/plugins.sh" 'notify-send -a demiArch -u critical "$1" "$2"'
check "spotify: theme failure warning is critical" \
  has "$repo/packages/spotify/demiarch-spotify" 'notify-send -u critical Spotify'
check "sound.sh: die() errors are critical, the output switch message stays normal" \
  bash -c 'grep -Fq "notify \"\$*\" critical" "$1" && grep -Fq -- "-u \"\${2:-normal}\"" "$1" &&
    grep -Fq "notify \"\$msg\"" "$1"' _ "$hypr/sound.sh"
check "channel.sh: channel change warnings are critical, success messages stay normal" \
  bash -c 'grep -Fq "was not changed\" critical" "$1" &&
    grep -Fq "sudo demiarch channel set \$name\" critical" "$1" &&
    grep -Fq "update channel\${out:+: \$out}\" critical" "$1" &&
    grep -Fq "notify \"Update channel: \$name (\$(follows \"\$name\"))\"" "$1"' _ "$hypr/channel.sh"
check "settings.sh: settings errors are critical" \
  bash -c 'grep -Fq "called \$id\" critical" "$1" && grep -Fq "registered\" critical" "$1"' \
  _ "$hypr/settings.sh"

# Normal notifications stay normal: welcome, position changes, saved screenshots, displays.
normal_stay_normal() {
  ! grep -q -- '-u critical' "$hypr/welcome.sh" &&
    ! grep -q -- '-u critical' "$hypr/notifications.sh" &&
    ! grep -q -- '-u critical' "$hypr/screenshot-freeze.c" &&
    ! grep -q -- 'critical' "$hypr/displays.py" &&
    ! grep -q -- '-u critical' "$hypr/windows.sh" &&
    ! grep -q -- '-u critical' "$hypr/titlebars.sh"
}
check "normal notifications (welcome, position, screenshot saved, displays) stay normal" \
  normal_stay_normal

printf '\nPassed: %d, Failed: %d\n' "$passed" "$failed"
(( failed == 0 ))
