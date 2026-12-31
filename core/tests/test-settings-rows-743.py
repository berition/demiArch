#!/usr/bin/env python3
"""Settings row layout and modified state (#743, part 1).

Checks the reserved Reset slot, the accent bar, Reduced Effects, float digits for
small wobble values, and that modified means the value differs from the shipped default.
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(TESTS_DIR), "desktops", "shared", "hypr")

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"ok   {name}")
        passed += 1
    else:
        print(f"FAIL {name}" + (f" ({detail})" if detail else ""))
        failed += 1


CHILD = r'''
import importlib.machinery, importlib.util, json, os, sys, time
HYPR = sys.argv[1]
sys.path.insert(0, HYPR)
import demiarch_gtk as dg
from gi.repository import Gtk, GLib
dg.init()

def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

def pump(seconds=0.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        ctx = GLib.MainContext.default()
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.01)

def walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from walk(child)

def labels(widget):
    return [w.get_text() for w in walk(widget) if isinstance(w, Gtk.Label)]

hs = load("hs_743", "hyprland-settings.py")
live = {
    "decoration:wobble:enabled": True,
    "decoration:wobble:intensity": 1.0,
    "decoration:wobble:stiffness": 400.0,
    "decoration:wobble:damping": 24.0,
    "decoration:wobble:mass": 0.0001,
    "decoration:wobble:mesh": 5,
    "decoration:wobble:value_epsilon": 0.25,
    "decoration:wobble:velocity_epsilon": 2.0,
}
hs.query_live_values = lambda environ=None: dict(live)
hs.in_hyprland = lambda environ=None: True

saved = {
    "decoration:wobble:value_epsilon": 0.25,
    "decoration:wobble:velocity_epsilon": "2",
    "decoration:wobble:mass": 0.0001,
    "decoration:wobble:intensity": 1.0,
    "decoration:wobble:stiffness": 400,
    "decoration:wobble:damping": 24,
    "decoration:wobble:mesh": 5,
    "decoration:wobble:enabled": True,
}
path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as fh:
    json.dump(saved, fh)

ctrl, Gtk = hs.create_window()
win = ctrl.win
win.show_all()
pump(0.4)
ctrl.search_entry.set_text("wobble")
pump(0.3)

def spin_of(key):
    ind, _rst = ctrl.row_widgets[key]
    for child in walk(ind.row):
        if isinstance(child, Gtk.SpinButton):
            return child
    return None

mass = spin_of("decoration:wobble:mass")
assert mass is not None and mass.get_text() == "0.0001", None if mass is None else mass.get_text()
assert mass.get_digits() >= 4

for key in (
    "decoration:wobble:mass",
    "decoration:wobble:value_epsilon",
    "decoration:wobble:velocity_epsilon",
    "decoration:wobble:intensity",
    "decoration:wobble:stiffness",
    "decoration:wobble:damping",
    "decoration:wobble:mesh",
    "decoration:wobble:enabled",
):
    ind, rst = ctrl.row_widgets[key]
    assert not ind.get_visible(), key + " marked modified at its shipped default"
    assert not rst.get_visible(), key + " shows Reset at its shipped default"
    assert not hs.setting_is_modified(key, ctrl.overrides), key

ctrl.mod_toggle.set_active(True)
pump()
shown = [o["key"] for o in ctrl.filtered_options()]
assert not any(k.startswith("decoration:wobble:") for k in shown), shown
ctrl.mod_toggle.set_active(False)
pump()

changed = {
    "decoration:wobble:mass": 0.0002,
    "decoration:wobble:value_epsilon": 0.4,
    "decoration:wobble:velocity_epsilon": 3,
    "decoration:wobble:intensity": 0.5,
    "decoration:wobble:stiffness": 200,
    "decoration:wobble:damping": 12,
    "decoration:wobble:mesh": 8,
    "decoration:wobble:enabled": False,
}
for key, value in changed.items():
    ctrl.apply_option(key, value)
pump(0.3)
for key in changed:
    ind, rst = ctrl.row_widgets[key]
    assert ind.get_visible(), key + " not marked modified after a change"
    assert rst.get_visible(), key + " Reset hidden after a change"
ctrl.mod_toggle.set_active(True)
pump()
shown = set(o["key"] for o in ctrl.filtered_options())
assert set(changed) <= shown, shown
ctrl.mod_toggle.set_active(False)
pump()

for key in changed:
    ctrl.reset_option(key)
pump(0.3)
for key in changed:
    ind, _rst = ctrl.row_widgets[key]
    assert not ind.get_visible(), key + " still modified after reset"

# Source tags: Hyprland rows carry a quiet dim-label "Hyprland" tag (not a badge pill).
mass_row = ctrl.row_widgets["decoration:wobble:mass"][0].row
assert getattr(mass_row, "setting_source", None) == "Hyprland"
src = mass_row.source_label
assert src.get_text() == "Hyprland"
sctx = src.get_style_context()
assert sctx.has_class("dim-label") and sctx.has_class("demiarch-setting-source")
assert not sctx.has_class("demiarch-badge")

# Dedicated demiArch panel rows decorated by demiarch_gtk carry a quiet "demiArch" tag.
demo_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
dg.style(demo_card, "demiarch-card")
demo_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
demo_texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
demo_texts.pack_start(Gtk.Label(label="Show clock", xalign=0), False, False, 0)
demo_desc = Gtk.Label(label="Display the time on the bar.", xalign=0)
dg.style(demo_desc, "demiarch-empty")
demo_texts.pack_start(demo_desc, False, False, 0)
demo_row.pack_start(demo_texts, True, True, 0)
demo_row.pack_end(Gtk.Switch(), False, False, 0)
demo_card.pack_start(demo_row, False, False, 0)
dg.decorate_settings_rows(demo_card)
assert getattr(demo_row, "setting_source", None) == "demiArch"
dsrc = demo_row.source_label
assert dsrc.get_text() == "demiArch"
dctx = dsrc.get_style_context()
assert dctx.has_class("dim-label") and dctx.has_class("demiarch-setting-source")
assert not dctx.has_class("demiarch-badge")

ctrl.search_entry.set_text("")
ctrl.cat_list.select_row(ctrl.cat_rows["decoration"])
pump(0.3)

# Layout: switch, spinner, dropdown. Control x stays put, Reset is left of the control.
cases = {
    "switch": "decoration:blur:enabled",
    "spin": "decoration:blur:size",
    "dropdown": "decoration:blur:variant",
}

def control_x(key):
    ind, rst = ctrl.row_widgets[key]
    control = ind.row.setting_control
    pos = control.translate_coordinates(win, 0, 0)
    reset_pos = rst.translate_coordinates(win, 0, 0)
    slot = ind.row.reset_slot.translate_coordinates(win, 0, 0)
    return pos[0], reset_pos, slot, rst, ind

before = {}
for kind, key in cases.items():
    x, reset_pos, slot, rst, ind = control_x(key)
    before[kind] = x
    assert slot[0] < x, (kind, slot, x)
    assert not rst.get_visible()
    assert not rst.get_can_focus()
    assert "Modified" not in labels(ind.row), labels(ind.row)
    assert not ind.get_visible()

ctrl.apply_option("decoration:blur:enabled", False)
ctrl.apply_option("decoration:blur:size", 6)
ctrl.apply_option("decoration:blur:variant", 1)
pump(0.35)
for kind, key in cases.items():
    x, reset_pos, slot, rst, ind = control_x(key)
    assert x == before[kind], (kind, before[kind], x)
    assert rst.get_visible() and rst.get_can_focus()
    assert reset_pos[0] < x, (kind, reset_pos, x)
    assert ind.get_visible(), kind
    assert "Modified" not in labels(ind.row)

for kind, key in cases.items():
    ctrl.reset_option(key)
pump(0.35)
for kind, key in cases.items():
    x, reset_pos, slot, rst, ind = control_x(key)
    assert x == before[kind], (kind, "after reset", before[kind], x)
    assert not rst.get_visible()
    assert not ind.get_visible()

# Fade: a user change starts transparent and reaches full opacity, unless Reduced Effects is on.
key = "decoration:blur:size"
ind, _rst = ctrl.row_widgets[key]
ctrl.apply_option(key, 4)
assert ind.timer is not None, "fade did not start"
assert ind.get_opacity() < 1.0, ind.get_opacity()
pump(0.3)
assert ind.get_opacity() == 1.0, ind.get_opacity()
assert ind.timer is None
ctrl.reset_option(key)
pump(0.2)

reduced = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "reduced-effects.json")
with open(reduced, "w", encoding="utf-8") as fh:
    json.dump({"enabled": True}, fh)
ind, _rst = ctrl.row_widgets[key]
ctrl.apply_option(key, 5)
assert ind.timer is None, "fade ran with Reduced Effects on"
assert ind.get_opacity() == 1.0
assert ind.get_visible()
ctrl.reset_option(key)
pump(0.2)

os.remove(reduced)
ind, _rst = ctrl.row_widgets[key]
ctrl.apply_option(key, 7)
assert ind.timer is not None, "fade did not start after turning Reduced Effects off"
hs.set_reduced_effects(True)
assert ind.timer is None, "turning Reduced Effects on did not finish the fade"
assert ind.get_opacity() == 1.0

win.destroy()
print("ROWS_OK")
'''


def main():
    if not shutil.which("xvfb-run"):
        check("xvfb-run available", False)
        print(f"Passed: {passed}, Failed: {failed}, Total: {passed + failed}")
        return 1
    tmp = tempfile.mkdtemp(prefix="demiarch-743-")
    env = os.environ.copy()
    for name in list(env):
        if name.startswith("DEMIARCH_") or name in (
            "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "XDG_DATA_HOME", "XDG_CACHE_HOME",
        ):
            env.pop(name, None)
    env["HOME"] = tmp
    env["XDG_CONFIG_HOME"] = os.path.join(tmp, ".config")
    env["XDG_STATE_HOME"] = os.path.join(tmp, ".local", "state")
    env["XDG_RUNTIME_DIR"] = os.path.join(tmp, "run")
    for path in (env["XDG_CONFIG_HOME"], env["XDG_STATE_HOME"], env["XDG_RUNTIME_DIR"]):
        os.makedirs(path, mode=0o700, exist_ok=True)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GDK_BACKEND"] = "x11"
    helper = os.path.join(tmp, "rows.py")
    with open(helper, "w", encoding="utf-8") as fh:
        fh.write(CHILD)
    res = subprocess.run(
        ["xvfb-run", "-a", sys.executable, helper, HYPR],
        env=env, capture_output=True, text=True, timeout=60,
    )
    check(
        "settings rows: wobble defaults, digits, Reset slot, accent bar, Reduced Effects fade",
        res.returncode == 0 and "ROWS_OK" in res.stdout,
        (res.stderr or res.stdout).strip()[-800:],
    )
    with open(os.path.join(TESTS_DIR, "run-all.sh"), encoding="utf-8") as fh:
        check("registered in run-all.sh", "test-settings-rows-743" in fh.read())
    print(f"Passed: {passed}, Failed: {failed}, Total: {passed + failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
