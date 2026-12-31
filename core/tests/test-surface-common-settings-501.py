#!/usr/bin/env python3
"""Tests for #501: everyday Hyprland settings surfaced in the Windows and Keyboard panels.

Both panels read and write the Settings -> Advanced store
(~/.config/demiarch/hyprland-settings.json and the generated hyprland-settings.lua) through
hyprland-settings.py, and trigger the same reload.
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
CORE_DIR = os.path.dirname(TESTS_DIR)
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
STORE_PY = os.path.join(HYPR_DIR, "hyprland-settings.py")
WINDOWS_PY = os.path.join(HYPR_DIR, "windows-settings.py")
KEYBOARD_PY = os.path.join(HYPR_DIR, "keyboard-settings.py")
COMMON_PY = os.path.join(HYPR_DIR, "common-settings.py")

WINDOWS_KEYS = [
    "general:border_size",
    "decoration:rounding",
    "general:gaps_in",
    "general:gaps_out",
    "animations:enabled",
    "decoration:wobble:enabled",
]
MOUSE_KEYS = ["input:sensitivity", "input:accel_profile"]
TOUCHPAD_KEYS = [
    "input:touchpad:scroll_factor",
    "input:touchpad:natural_scroll",
    "input:touchpad:tap-to-click",
]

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


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Env:
    """Temporary HOME with a mock hyprctl that logs its arguments."""

    def __init__(self, live=False):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-501-")
        self.cfg = os.path.join(self.tmp, ".config")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        os.makedirs(os.path.join(self.cfg, "demiarch"))
        self.log = os.path.join(self.tmp, "hyprctl.log")
        mock = os.path.join(self.bin, "hyprctl")
        with open(mock, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                f'printf "%s\\n" "$*" >> "{self.log}"\n'
                'if [[ $1 == descriptions ]]; then\n'
                '  printf \'[{"name":"general:border_size","current":3},'
                '{"name":"decoration:rounding","current":7},'
                '{"name":"general:gaps_in","current":8},'
                '{"name":"general:gaps_out","current":16},'
                '{"name":"decoration:wobble:enabled","current":true},'
                '{"name":"input:touchpad:natural_scroll","current":true}]\\n\'\n'
                "fi\n"
                "exit 0\n"
            )
        os.chmod(mock, 0o755)
        self.env = dict(os.environ)
        self.env.update(
            HOME=self.tmp,
            XDG_CONFIG_HOME=self.cfg,
            XDG_STATE_HOME=os.path.join(self.tmp, ".local", "state"),
            PATH=f"{self.bin}:{os.environ.get('PATH', '')}",
        )
        self.env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        if live:
            self.env["HYPRLAND_INSTANCE_SIGNATURE"] = "test-sig"
        self.json = os.path.join(self.cfg, "demiarch", "hyprland-settings.json")
        self.lua = os.path.join(self.cfg, "demiarch", "hyprland-settings.lua")

    def apply_env(self):
        os.environ.clear()
        os.environ.update(self.env)

    def run(self, args):
        return subprocess.run(args, env=self.env, capture_output=True, text=True, timeout=60)

    def reloads(self):
        if not os.path.exists(self.log):
            return 0
        with open(self.log, encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip() == "reload")

    def clear_log(self):
        if os.path.exists(self.log):
            os.unlink(self.log)

    def saved(self):
        if not os.path.exists(self.json):
            return {}
        with open(self.json, encoding="utf-8") as fh:
            return json.load(fh)

    def lua_text(self):
        if not os.path.exists(self.lua):
            return ""
        with open(self.lua, encoding="utf-8") as fh:
            return fh.read()

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def dump(env, script):
    res = env.run([sys.executable, script, "--dump"])
    try:
        return json.loads(res.stdout)
    except ValueError:
        return {"_error": res.stdout + res.stderr}


def advanced_get(env, key):
    return env.run([sys.executable, STORE_PY, "get", key]).stdout.strip()


def test_defaults_and_overrides(store):
    env = Env(live=False)
    try:
        env.apply_env()
        for key in WINDOWS_KEYS + MOUSE_KEYS + TOUCHPAD_KEYS:
            state = store.read_setting(key)
            check(
                f"default (no Hyprland, no override): {key} is the schema default",
                state["value"] == store.BY_KEY[key]["default"] and state["modified"] is False,
                str(state),
            )
    finally:
        env.close()

    env = Env(live=True)
    try:
        env.apply_env()
        win = dump(env, WINDOWS_PY)["common"]
        kbd = dump(env, KEYBOARD_PY)["common"]
        expected = {
            "general:border_size": 3,
            "decoration:rounding": 7,
            "general:gaps_in": 8,
            "general:gaps_out": 16,
            "decoration:wobble:enabled": True,
        }
        check(
            "live values (as shipped by visuals.lua) show in the Windows panel dump",
            all(win[k]["value"] == v and not win[k]["modified"] for k, v in expected.items()),
            str(win),
        )
        check(
            "live touchpad natural scroll shows in the Keyboard panel dump",
            kbd["input:touchpad:natural_scroll"]["value"] is True,
            str(kbd),
        )
        check(
            "live values match what Settings -> Advanced reports",
            advanced_get(env, "general:border_size") == "3"
            and advanced_get(env, "decoration:rounding") == "7",
        )

        # Override set from Advanced is visible in the top-level panels.
        env.run([sys.executable, STORE_PY, "set", "general:border_size", "6"])
        env.run([sys.executable, STORE_PY, "set", "input:sensitivity", "-0.5"])
        win = dump(env, WINDOWS_PY)["common"]
        kbd = dump(env, KEYBOARD_PY)["common"]
        check(
            "override from Advanced shows in Windows panel",
            win["general:border_size"]["value"] == 6 and win["general:border_size"]["modified"],
            str(win["general:border_size"]),
        )
        check(
            "override from Advanced shows in Keyboard panel",
            kbd["input:sensitivity"]["value"] == -0.5 and kbd["input:sensitivity"]["modified"],
            str(kbd["input:sensitivity"]),
        )

        # Store API used by the panels: set writes JSON + Lua and reloads.
        env.clear_log()
        norm, reloaded = store.set_setting("general:gaps_in", "4 6")
        check(
            "set_setting: css_gap normalized, JSON written, Lua regenerated, reload called",
            norm == "4 6 4 6"
            and env.saved().get("general:gaps_in") == "4 6 4 6"
            and "gaps_in" in env.lua_text()
            and reloaded
            and env.reloads() == 1,
            f"{norm} {env.saved()} reloads={env.reloads()}",
        )
        check(
            "set_setting keeps overrides written earlier by Advanced",
            env.saved().get("general:border_size") == 6 and env.saved().get("input:sensitivity") == -0.5,
            str(env.saved()),
        )

        for key, bad in (
            ("general:border_size", 21),
            ("decoration:rounding", -1),
            ("input:sensitivity", 2),
            ("input:accel_profile", "bogus"),
            ("animations:enabled", "maybe"),
        ):
            before = env.saved()
            try:
                store.set_setting(key, bad)
                rejected = False
            except ValueError:
                rejected = True
            check(f"validation: {key} rejects {bad!r} and leaves the store unchanged",
                  rejected and env.saved() == before)

        env.clear_log()
        removed, reloaded = store.reset_setting("general:gaps_in")
        removed_again, reloaded_again = store.reset_setting("general:gaps_in")
        check(
            "reset_setting removes only that override, regenerates Lua, reloads once",
            removed and reloaded and env.reloads() == 1
            and "general:gaps_in" not in env.saved()
            and "gaps_in" not in env.lua_text()
            and env.saved().get("general:border_size") == 6,
            str(env.saved()),
        )
        check(
            "reset_setting on a key without an override writes nothing and does not reload",
            removed_again is False and reloaded_again is False and env.reloads() == 1,
        )
        check(
            "after reset the Windows panel shows the live value again",
            dump(env, WINDOWS_PY)["common"]["general:gaps_in"] == {
                "key": "general:gaps_in", "value": 8, "modified": False, "default": 5
            },
            str(dump(env, WINDOWS_PY)["common"]["general:gaps_in"]),
        )

        # Symlink refusal is inherited from the Advanced store.
        victim = os.path.join(env.tmp, "victim")
        with open(victim, "w", encoding="utf-8") as fh:
            fh.write("SAFE")
        os.unlink(env.json)
        os.symlink(victim, env.json)
        try:
            store.set_setting("decoration:rounding", 3)
            refused = False
        except (ValueError, OSError):
            refused = True
        with open(victim, encoding="utf-8") as fh:
            check("security: set_setting refuses a symlinked hyprland-settings.json",
                  refused and fh.read() == "SAFE")
    finally:
        env.close()


GUI_PROBE = r'''
import importlib.machinery, importlib.util, json, os, sys
HYPR = sys.argv[1]
STORE_PY = os.path.join(HYPR, "hyprland-settings.py")
sys.path.insert(0, HYPR)
import demiarch_gtk as dg
dg.init()
from gi.repository import Gtk

def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()

def walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from walk(child)

def saved():
    path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.json")
    if not os.path.exists(path):
        return {}
    return json.load(open(path))

def lua():
    path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.lua")
    return open(path).read() if os.path.exists(path) else ""

def reloads():
    path = os.environ["HYPRCTL_LOG"]
    if not os.path.exists(path):
        return 0
    return sum(1 for line in open(path) if line.strip() == "reload")

def edge_controls(card):
    """Controls at the top and bottom edges of a card: switches and radio buttons."""
    rows = [c for c in card.get_children() if c.get_visible()]
    def kinds(widget):
        found = set()
        for w in walk(widget):
            if isinstance(w, Gtk.Switch):
                found.add("switch")
            elif isinstance(w, Gtk.RadioButton):
                found.add("radio")
        return found
    return kinds(rows[0]) if rows else set(), kinds(rows[-1]) if rows else set()

results = []
def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))

wm = load("windows_settings_501", os.path.join(HYPR, "windows-settings.py"))
km = load("keyboard_settings_501", os.path.join(HYPR, "keyboard-settings.py"))
store = load("store_501", STORE_PY)

# ---- Windows panel ----
wa = wm.WindowsSettings(dg, Gtk)
wa.win.show_all()
pump()
rows = wa.common.rows
check("windows: Borders and spacing card has the six everyday controls",
      list(rows) == ["general:border_size", "decoration:rounding", "general:gaps_in",
                     "general:gaps_out", "animations:enabled", "decoration:wobble:enabled"],
      str(list(rows)))
check("windows: shows live border size 3 and rounding 7",
      rows["general:border_size"]["widget"].get_value_as_int() == 3
      and rows["decoration:rounding"]["widget"].get_value_as_int() == 7)
check("windows: shows live gaps 8 and 16, wobble on",
      rows["general:gaps_in"]["widget"].get_text() == "8"
      and rows["general:gaps_out"]["widget"].get_text() == "16"
      and rows["decoration:wobble:enabled"]["widget"].get_active())
check("windows: Reset buttons are hidden and insensitive while nothing is overridden",
      all(info["reset"].get_label() == "Reset" and not info["reset"].get_sensitive() and not info["reset"].get_visible() for info in rows.values()))

before = reloads()
rows["general:border_size"]["widget"].set_value(5)
pump()
check("windows: changing border size writes hyprland-settings.json",
      saved().get("general:border_size") == 5, str(saved()))
check("windows: changing border size regenerates hyprland-settings.lua",
      "border_size = 5" in lua(), lua())
check("windows: changing border size triggers hyprctl reload", reloads() == before + 1)
r = __import__("subprocess").run([sys.executable, STORE_PY, "get", "general:border_size"],
                                 capture_output=True, text=True)
check("windows: border size change is visible in Settings -> Advanced", r.stdout.strip() == "5", r.stdout)

rows["decoration:rounding"]["widget"].set_value(12)
gap = rows["general:gaps_out"]["widget"]
gap.set_text("10 20")
gap.emit("activate")
rows["animations:enabled"]["widget"].set_active(False)
rows["decoration:wobble:enabled"]["widget"].set_active(False)
pump()
s = saved()
check("windows: rounding, gaps, animations, and wobble all land in the same store",
      s.get("decoration:rounding") == 12 and s.get("general:gaps_out") == "10 20 10 20"
      and s.get("animations:enabled") is False and s.get("decoration:wobble:enabled") is False,
      str(s))
check("windows: generated Lua carries rounding, gaps, animations, and wobble",
      "rounding = 12" in lua() and "animations" in lua() and "enabled = false" in lua()
      and "wobble" in lua(), lua())

# Advanced changes a value; the open Windows panel picks it up on reload.
__import__("subprocess").run([sys.executable, STORE_PY, "set", "decoration:rounding", "2"],
                             capture_output=True, text=True)
wa.reload()
pump()
check("windows: a change made in Advanced shows in the Windows panel",
      rows["decoration:rounding"]["widget"].get_value_as_int() == 2
      and rows["decoration:rounding"]["reset"].get_sensitive())

# Per-row Default removes just that override.
rows["general:border_size"]["reset"].clicked()
pump()
check("windows: Reset button removes the border override only",
      "general:border_size" not in saved() and "border_size" not in lua()
      and rows["general:border_size"]["widget"].get_value_as_int() == 3
      and saved().get("decoration:rounding") == 2,
      str(saved()))

# Invalid gap is rejected and the field goes back to the stored value.
gap = rows["general:gaps_in"]["widget"]
gap.set_text("abc")
gap.emit("activate")
pump()
check("windows: invalid gap is rejected and not saved",
      "general:gaps_in" not in saved() and gap.get_text() == "8", gap.get_text())

# Out-of-range spin values cannot be entered; bounds come from the schema.
adj = rows["general:border_size"]["widget"].get_adjustment()
check("windows: border size spin uses the schema bounds 0..20",
      adj.get_lower() == 0 and adj.get_upper() == 20)

# Panel reset removes the surfaced overrides.
wa.on_reset(None)
pump()
s = saved()
check("windows: Reset to defaults removes the surfaced overrides",
      not any(k in s for k in ["general:border_size", "decoration:rounding", "general:gaps_in",
                               "general:gaps_out", "animations:enabled",
                               "decoration:wobble:enabled"]),
      str(s))
check("windows: Reset to defaults restores displayed live values",
      rows["decoration:rounding"]["widget"].get_value_as_int() == 7
      and rows["animations:enabled"]["widget"].get_active())

# Proximity rule between neighboring cards.
scroll_box = None
for w in walk(wa.win.content):
    if isinstance(w, Gtk.Box) and w.get_orientation() == Gtk.Orientation.VERTICAL:
        kids = w.get_children()
        if len(kids) >= 6 and all(k.get_style_context().has_class("demiarch-card") for k in kids):
            scroll_box = w
cards = scroll_box.get_children() if scroll_box else []
titles = []
for card in cards:
    label = next((w.get_text() for w in walk(card) if isinstance(w, Gtk.Label)), "")
    titles.append(label)
check("windows: card order is summary, title bars, focus, reduced effects, borders and spacing, layout",
      titles[:6] == ["Current desktop mode", "Title bars", "Focus on hover",
                     "Reduced Effects / Low-Power",
                     "Borders and spacing", "Tiling layout"],
      str(titles))
violations = []
for a, b in zip(cards, cards[1:]):
    _top_a, bottom_a = edge_controls(a)
    top_b, _bottom_b = edge_controls(b)
    if bottom_a & top_b:
        violations.append((bottom_a, top_b))
check("windows: no identical toggle controls at facing edges of neighboring cards",
      cards and not violations, str(violations))
wa.win.destroy()

# ---- Keyboard panel ----
ka = km.KeyboardSettings(dg, Gtk)
ka.win.show_all()
pump()
mrows = ka.mouse.rows
trows = ka.touchpad.rows
check("keyboard: Mouse card has pointer speed and acceleration profile",
      list(mrows) == ["input:sensitivity", "input:accel_profile"], str(list(mrows)))
check("keyboard: Touchpad card has scroll speed, natural scrolling, tap to click",
      list(trows) == ["input:touchpad:scroll_factor", "input:touchpad:natural_scroll",
                      "input:touchpad:tap-to-click"], str(list(trows)))
check("keyboard: shows defaults and live natural scroll on",
      mrows["input:sensitivity"]["widget"].get_value() == 0
      and trows["input:touchpad:natural_scroll"]["widget"].get_active()
      and trows["input:touchpad:tap-to-click"]["widget"].get_active())

before = reloads()
mrows["input:sensitivity"]["widget"].set_value(-0.25)
pump()
check("keyboard: pointer speed writes the Advanced store, Lua, and reloads",
      saved().get("input:sensitivity") == -0.25 and "sensitivity = -0.25" in lua()
      and reloads() == before + 1, f"{saved()} {lua()}")
combo = mrows["input:accel_profile"]["widget"]
combo.set_active_id("flat")
pump()
trows["input:touchpad:scroll_factor"]["widget"].set_value(1.5)
trows["input:touchpad:natural_scroll"]["widget"].set_active(False)
trows["input:touchpad:tap-to-click"]["widget"].set_active(False)
pump()
s = saved()
check("keyboard: acceleration, touchpad scroll, natural scroll, tap to click saved",
      s.get("input:accel_profile") == "flat" and s.get("input:touchpad:scroll_factor") == 1.5
      and s.get("input:touchpad:natural_scroll") is False
      and s.get("input:touchpad:tap-to-click") is False, str(s))
check("keyboard: generated Lua has touchpad table with tap_to_click",
      "accel_profile" in lua() and "touchpad" in lua() and "tap_to_click = false" in lua(), lua())
r = __import__("subprocess").run([sys.executable, STORE_PY, "get", "input:accel_profile"],
                                 capture_output=True, text=True)
check("keyboard: acceleration change is visible in Settings -> Advanced",
      r.stdout.strip() == "flat", r.stdout)

__import__("subprocess").run([sys.executable, STORE_PY, "set", "input:sensitivity", "0.4"],
                             capture_output=True, text=True)
__import__("subprocess").run([sys.executable, STORE_PY, "reset", "input:accel_profile"],
                             capture_output=True, text=True)
ka.reload()
pump()
check("keyboard: changes made in Advanced show in the Keyboard panel",
      abs(mrows["input:sensitivity"]["widget"].get_value() - 0.4) < 1e-6
      and combo.get_child().get_text() == "",
      combo.get_child().get_text())

trows["input:touchpad:tap-to-click"]["reset"].clicked()
pump()
check("keyboard: Reset button removes only the tap-to-click override",
      "input:touchpad:tap-to-click" not in saved()
      and trows["input:touchpad:tap-to-click"]["widget"].get_active()
      and saved().get("input:sensitivity") == 0.4, str(saved()))

# Empty acceleration entry means default.
combo.get_child().set_text("")
combo.get_child().emit("activate")
pump()

ka.on_reset(None)
pump()
s = saved()
check("keyboard: Reset to defaults removes mouse and touchpad overrides",
      not any(k in s for k in ["input:sensitivity", "input:accel_profile",
                               "input:touchpad:scroll_factor", "input:touchpad:natural_scroll",
                               "input:touchpad:tap-to-click"]), str(s))
check("keyboard: Reset to defaults leaves the Caps Lock swap off",
      not ka.switch.get_active())

kcards = None
for w in walk(ka.win.content):
    if isinstance(w, Gtk.Box) and w.get_orientation() == Gtk.Orientation.VERTICAL:
        kids = w.get_children()
        if len(kids) == 3 and all(k.get_style_context().has_class("demiarch-card") for k in kids):
            kcards = kids
violations = []
for a, b in zip(kcards or [], (kcards or [])[1:]):
    _top_a, bottom_a = edge_controls(a)
    top_b, _bottom_b = edge_controls(b)
    if bottom_a & top_b:
        violations.append((bottom_a, top_b))
check("keyboard: cards are keyboard, Mouse, Touchpad", kcards is not None and len(kcards) == 3)
check("keyboard: no identical toggle controls at facing edges of neighboring cards",
      kcards is not None and not violations, str(violations))
if kcards:
    first_bottom = edge_controls(kcards[0])[1]
    mouse_top = edge_controls(kcards[1])[0]
    check("keyboard: keyboard card ends with its switch, Mouse card does not start with one",
          "switch" in first_bottom and "switch" not in mouse_top,
          f"{first_bottom} {mouse_top}")
ka.win.destroy()

for name, ok, detail in results:
    print(("ok   " if ok else "FAIL ") + "gui: " + name + ("" if ok else f" ({detail})"))
print("GUI_DONE")
'''


def test_gui():
    env = Env(live=True)
    try:
        env.env["HYPRCTL_LOG"] = env.log
        cmd = [sys.executable, "-c", GUI_PROBE, HYPR_DIR]
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", *cmd]
        res = subprocess.run(cmd, env=env.env, capture_output=True, text=True, timeout=120)
        lines = [line for line in res.stdout.splitlines() if line.startswith(("ok   gui:", "FAIL gui:"))]
        for line in lines:
            check(line[5:], line.startswith("ok"), "")
        check(
            "gui headless (xvfb-run): probe finished",
            res.returncode == 0 and "GUI_DONE" in res.stdout and len(lines) >= 25,
            (res.stderr or res.stdout).strip()[-800:],
        )
    finally:
        env.close()



ADVANCED_PROBE = r'''
import importlib.machinery, importlib.util, json, os, sys
HYPR = sys.argv[1]
sys.path.insert(0, HYPR)

def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

store = load("store_adv_501", os.path.join(HYPR, "hyprland-settings.py"))
import demiarch_gtk as dg
dg.init()
from gi.repository import Gtk

def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()

def walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from walk(child)

def saved():
    path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.json")
    if not os.path.exists(path):
        return {}
    return json.load(open(path))

def write_saved(data):
    path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.json")
    with open(path, "w") as fh:
        json.dump(data, fh)

def row_for(ctrl, key):
    for row in walk(ctrl.opt_box):
        if isinstance(row, Gtk.Box) and row.get_orientation() == Gtk.Orientation.HORIZONTAL:
            labels = [w.get_text() for w in row.get_children()[0].get_children()[0].get_children()
                      if isinstance(w, Gtk.Label)] if row.get_children() and isinstance(row.get_children()[0], Gtk.Box) and row.get_children()[0].get_children() else []
            if key in labels:
                return row
    return None

def shown_spin(ctrl, key):
    row = row_for(ctrl, key)
    if row is None:
        return None
    for w in walk(row):
        if isinstance(w, Gtk.SpinButton):
            return w.get_value_as_int()
    return None

def shown_modified(ctrl, key):
    pair = ctrl.row_widgets.get(key)
    return None if pair is None else pair[0].get_visible()

def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + "advanced: " + name + ("" if cond else f" ({detail})"))

def open_advanced():
    ctrl, _gtk = store.create_window()
    pump()
    return ctrl

def show(ctrl, category):
    ctrl.search_entry.set_text("")
    ctrl.cat_list.select_row(ctrl.cat_rows[category])
    pump()

# ---- apply in Advanced keeps a panel change made while Advanced was open ----
write_saved({})
ctrl = open_advanced()
store.set_setting("general:border_size", 6)          # Windows panel, separate process
ctrl.apply_option("decoration:rounding", 12)          # unrelated edit in Advanced
pump()
s = saved()
check("apply: panel's border_size override survives an unrelated Advanced edit",
      s.get("general:border_size") == 6 and s.get("decoration:rounding") == 12, str(s))
check("apply: Advanced keeps the panel's override in memory",
      ctrl.overrides.get("general:border_size") == 6, str(ctrl.overrides))
show(ctrl, "general")
check("apply: Advanced shows the panel's border_size value",
      shown_spin(ctrl, "general:border_size") == 6, str(shown_spin(ctrl, "general:border_size")))
check("apply: Advanced marks the panel's border_size as modified",
      shown_modified(ctrl, "general:border_size") is True, str(shown_modified(ctrl, "general:border_size")))
lua = open(os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.lua")).read()
check("apply: generated Lua keeps both overrides", "border_size = 6" in lua and "rounding = 12" in lua, lua)

# Refreshing must not write: a redraw with stale widgets must not save old values.
before = saved()
ctrl.loading = False
ctrl.refresh_controls()
pump()
check("refresh: redrawing Advanced controls does not write the store", saved() == before, str(saved()))
ctrl.win.destroy()

# ---- per-option reset in Advanced keeps a panel change ----
write_saved({"decoration:rounding": 9})
ctrl = open_advanced()
store.set_setting("general:border_size", 7)
ctrl.reset_option("decoration:rounding")
pump()
s = saved()
check("per-option reset: panel's border_size override survives resetting rounding",
      s == {"general:border_size": 7}, str(s))
show(ctrl, "general")
check("per-option reset: Advanced shows the panel's border_size value",
      shown_spin(ctrl, "general:border_size") == 7, str(shown_spin(ctrl, "general:border_size")))

# Resetting an option that a panel already reset still refreshes and keeps other changes.
store.set_setting("decoration:rounding", 4)
ctrl.reset_option("decoration:rounding")
store.reset_setting("decoration:rounding")
ctrl.reset_option("decoration:rounding")
pump()
check("per-option reset: resetting an already-reset option keeps the panel's change",
      saved() == {"general:border_size": 7}, str(saved()))
ctrl.win.destroy()

# ---- category reset in Advanced keeps a panel change in another category ----
write_saved({"decoration:rounding": 9, "decoration:wobble:enabled": False})
ctrl = open_advanced()
store.set_setting("general:gaps_in", 3)
show(ctrl, "decoration")
ctrl.on_reset_category(None)
pump()
s = saved()
check("category reset: panel's gaps_in override survives resetting Decoration",
      s == {"general:gaps_in": 3}, str(s))
show(ctrl, "general")
gaps_row = row_for(ctrl, "general:gaps_in")
gaps_text = None
if gaps_row is not None:
    for w in walk(gaps_row):
        if isinstance(w, Gtk.Entry):
            gaps_text = w.get_text()
check("category reset: Advanced shows the panel's gaps_in value", gaps_text == "3", str(gaps_text))

# Category reset when the category was modified only by a panel after Advanced opened.
store.set_setting("animations:enabled", False)
show(ctrl, "animations")
ctrl.on_reset_category(None)
pump()
check("category reset: resets a category a panel modified while Advanced was open",
      saved() == {"general:gaps_in": 3}, str(saved()))
ctrl.win.destroy()

# ---- Reset All clears everything on disk, including later panel changes ----
write_saved({})
ctrl = open_advanced()
store.set_setting("input:sensitivity", -0.5)
ctrl.on_reset_all(None)
pump()
check("reset all: clears overrides a panel saved while Advanced was open", saved() == {}, str(saved()))
ctrl.win.destroy()
print("ADV_DONE")
'''


def test_advanced_stale_cache():
    env = Env(live=True)
    try:
        cmd = [sys.executable, "-c", ADVANCED_PROBE, HYPR_DIR]
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", *cmd]
        res = subprocess.run(cmd, env=env.env, capture_output=True, text=True, timeout=120)
        lines = [
            line for line in res.stdout.splitlines()
            if line.startswith(("ok   advanced:", "FAIL advanced:"))
        ]
        for line in lines:
            check(line[5:], line.startswith("ok"), "")
        check(
            "advanced headless (xvfb-run): stale-cache probe finished",
            res.returncode == 0 and "ADV_DONE" in res.stdout and len(lines) >= 12,
            (res.stderr or res.stdout).strip()[-800:],
        )
    finally:
        env.close()

def test_wiring():
    for mode in ("floating", "tiling"):
        path = os.path.join(CORE_DIR, "desktops", mode, "profile.conf")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        check(
            f"wiring: {mode} profile links common-settings.py into ~/.config/hypr",
            "shared/hypr/common-settings.py:hypr/common-settings.py" in text,
        )
    with open(COMMON_PY, encoding="utf-8") as fh:
        common = fh.read()
    check(
        "single store: common-settings.py does not write files or call hyprctl itself",
        "hyprctl" not in common and "open(" not in common and "json.dump" not in common,
    )
    for path in (WINDOWS_PY, KEYBOARD_PY):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        check(
            f"single store: {os.path.basename(path)} uses common-settings.py and no own JSON store",
            "common-settings.py" in text and "hyprland-settings.json" not in text.replace(
                "~/.config/demiarch/hyprland-settings.json overrides", ""
            ),
        )
    with open(os.path.join(TESTS_DIR, "run-all.sh"), encoding="utf-8") as fh:
        check("wiring: registered in run-all.sh", "test-surface-common-settings-501" in fh.read())
    check("follow_mouse stays with Windows focus on hover",
          "input:follow_mouse" not in open(COMMON_PY, encoding="utf-8").read())


def main():
    store = load("hyprland_settings_501", STORE_PY)
    test_defaults_and_overrides(store)
    test_wiring()
    test_gui()
    test_advanced_stale_cache()
    print(f"Passed: {passed}, Failed: {failed}, Total: {passed + failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
