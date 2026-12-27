#!/usr/bin/env python3
"""Regression tests for Hyprland settings GUI (#420)."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.dirname(TESTS_DIR)
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
SETTINGS_APPS_DIR = os.path.join(CORE_DIR, "desktops", "shared", "settings-apps")
SCRIPT_PY = os.path.join(HYPR_DIR, "hyprland-settings.py")
SCRIPT_SH = os.path.join(HYPR_DIR, "hyprland-settings.sh")
SCHEMA_JSON = os.path.join(HYPR_DIR, "hyprland-settings-schema.json")
USER_SETTINGS_LUA = os.path.join(HYPR_DIR, "user-settings.lua")
HYPRLAND_LUA = os.path.join(HYPR_DIR, "hyprland.lua")
DESKTOP_FILE = os.path.join(SETTINGS_APPS_DIR, "demiarch-hyprland.desktop")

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


def load_module():
    loader = importlib.machinery.SourceFileLoader("hyprland_settings_mod", SCRIPT_PY)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_schema(mod):
    check("schema: 407 Hyprland 0.57.2 options loaded", len(mod.OPTIONS) == 407, f"got {len(mod.OPTIONS)}")
    check("schema: 22 categories present", len(mod.CATEGORIES) == 22, f"got {len(mod.CATEGORIES)}")
    types = {o["type"] for o in mod.OPTIONS}
    expected_types = {"bool", "int", "float", "string", "color", "gradient", "css_gap", "vec2", "font_weight"}
    check("schema: all 9 Hyprland value types present", types == expected_types, f"got {types}")
    check(
        "schema: includes layout:single_window_aspect_ratio as vec2",
        "layout:single_window_aspect_ratio" in mod.BY_KEY
        and mod.BY_KEY["layout:single_window_aspect_ratio"]["type"] == "vec2",
    )
    check(
        "schema: OptionMap entries present (general:resize_corner)",
        isinstance(mod.BY_KEY["general:resize_corner"].get("map"), dict)
        and mod.BY_KEY["general:resize_corner"]["map"].get("top_left") == 1,
    )
    check(
        "schema: hyphenated and dotted keys present",
        "input-capture:capture_modifiers" in mod.BY_KEY
        and "input:touchpad:tap-to-click" in mod.BY_KEY
        and "general:col.active_border" in mod.BY_KEY,
    )


def test_validation_and_escaping(mod):
    # Valid values across all 9 types
    check("validate bool", mod.validate_value("general:allow_tearing", "true") is True)
    check("validate int numeric", mod.validate_value("general:border_size", "4") == 4)
    check("validate int OptionMap name", mod.validate_value("general:resize_corner", "top_right") == 2)
    check("validate float", mod.validate_value("decoration:rounding_power", "10") == 10.0)
    check("validate string", mod.validate_value("general:locale", "en_US.UTF-8") == "en_US.UTF-8")
    check("validate color #hex -> rgba", mod.validate_value("misc:col.splash", "#112233") == "rgba(112233ff)")
    check(
        "validate gradient multi-stop",
        mod.validate_value("general:col.active_border", "#c1c1ff #e9b9d3 45deg")
        == "rgba(c1c1ffff) rgba(e9b9d3ff) 45deg",
    )
    check("validate css_gap single", mod.validate_value("general:gaps_in", "8") == 8)
    check("validate css_gap 4-side", mod.validate_value("general:gaps_out", "8 16 12 4") == "8 16 12 4")
    check("validate vec2", mod.validate_value("layout:single_window_aspect_ratio", "16,9") == [16.0, 9.0])
    check("validate font_weight int", mod.validate_value("group:groupbar:font_weight_active", "700") == 700)
    check("validate font_weight name", mod.validate_value("group:groupbar:font_weight_inactive", "bold") == "bold")

    # Rejections
    bad_cases = [
        ("unknown key", "general:not_a_real_key", "1"),
        ("key with shell metachar", "general:border_size;id", "1"),
        ("int out of range", "general:border_size", "999"),
        ("float NaN", "decoration:rounding_power", "nan"),
        ("color bare integer", "misc:col.splash", 0xFFFFFFFF),
        ("color invalid text", "misc:col.splash", "notacolor"),
        ("vec2 out of range", "layout:single_window_aspect_ratio", "9999,1"),
        ("string NUL byte", "general:locale", "en\x00bad"),
    ]
    all_rejected = True
    for label, k, v in bad_cases:
        try:
            mod.validate_value(k, v)
            all_rejected = False
            print(f"  expected rejection for {label}")
        except ValueError:
            pass
    check("validate: rejects invalid keys, ranges, bare-int colors, NaN, and NUL", all_rejected)

    # Injection safety in Lua output
    inj = '"; os.execute("touch /tmp/pwn"); --'
    lua_lit = mod.format_lua_value("general:locale", inj)
    check(
        "lua escaping: quotes/backslashes cannot break out of Lua string literal",
        lua_lit.startswith('"') and lua_lit.endswith('"') and r'\"; os.execute(\"' in lua_lit,
        lua_lit,
    )


def test_lua_execution(mod):
    if shutil.which("lua") is None:
        check("lua runtime: lua binary available", False, "lua not found on PATH")
        return

    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=os.path.join(tmp, ".config"))
        overrides = {
            "general:allow_tearing": True,
            "general:border_size": 4,
            "decoration:rounding_power": 10.0,
            "general:locale": 'en_"US"\test',
            "misc:col.splash": "#aabbcc",
            "general:col.active_border": "rgba(c1c1ffff) rgba(e9b9d3ff) 45deg",
            "general:gaps_in": 6,
            "general:gaps_out": "8 16 12 4",
            "layout:single_window_aspect_ratio": [4.0, 3.0],
            "group:groupbar:font_weight_active": 700,
            "input-capture:capture_modifiers": True,
            "input:touchpad:tap-to-click": False,
        }
        mod.save_overrides(overrides, environ=env)

        lua_harness = f"""
local captured = nil
hl = {{
  config = function(tbl) captured = tbl end,
}}
dofile({json.dumps(USER_SETTINGS_LUA)})
assert(captured ~= nil, "hl.config was not called")
assert(captured.general.allow_tearing == true)
assert(captured.general.border_size == 4)
assert(captured.decoration.rounding_power == 10)
assert(captured.general.locale == 'en_"US"\\test')
assert(type(captured.misc.col.splash) == "string" and captured.misc.col.splash == "rgba(aabbccff)")
assert(type(captured.general.col.active_border) == "table")
assert(captured.general.col.active_border.colors[1] == "rgba(c1c1ffff)")
assert(captured.general.col.active_border.colors[2] == "rgba(e9b9d3ff)")
assert(captured.general.col.active_border.angle == 45)
assert(captured.general.gaps_in == 6)
assert(captured.general.gaps_out.top == 8 and captured.general.gaps_out.left == 4)
assert(captured.layout.single_window_aspect_ratio[1] == 4 and captured.layout.single_window_aspect_ratio[2] == 3)
assert(captured.group.groupbar.font_weight_active == 700)
assert(captured.input_capture.capture_modifiers == true)
assert(captured.input.touchpad.tap_to_click == false)
print("LUA_OK")
"""
        res = subprocess.run(["lua", "-e", lua_harness], env=env, capture_output=True, text=True, timeout=10)
        check(
            "lua runtime: user-settings.lua loads generated overrides cleanly with exact Hyprland 0.57.2 types",
            res.returncode == 0 and "LUA_OK" in res.stdout,
            res.stderr.strip(),
        )


def test_persistence_symlinks_and_hyprctl(mod):
    with tempfile.TemporaryDirectory() as tmp:
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(bin_dir)
        log_file = os.path.join(tmp, "hyprctl.log")
        mock_hyprctl = os.path.join(bin_dir, "hyprctl")
        with open(mock_hyprctl, "w", encoding="utf-8") as fh:
            fh.write(
                f"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "{log_file}"
if [[ $1 == descriptions ]]; then
  printf '[{{"name":"general:border_size","current":7}},{{"name":"decoration:rounding","current":12}}]\n'
fi
exit 0
"""
            )
        os.chmod(mock_hyprctl, 0o755)

        cfg_home = os.path.join(tmp, ".config")
        env = dict(
            os.environ,
            HOME=tmp,
            XDG_CONFIG_HOME=cfg_home,
            PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
            HYPRLAND_INSTANCE_SIGNATURE="test-sig",
        )

        # Live descriptions query
        r_get = subprocess.run([sys.executable, SCRIPT_PY, "get", "general:border_size"], env=env, capture_output=True, text=True)
        check("live hyprctl descriptions: get reflects live effective value", r_get.returncode == 0 and r_get.stdout.strip() == "7", r_get.stdout)

        # Dry-run set does not write files or reload
        open(log_file, "w").close()
        r_dry = subprocess.run(
            [sys.executable, SCRIPT_PY, "set", "general:border_size", "5", "--dry-run"],
            env=env, capture_output=True, text=True,
        )
        check(
            "cli set --dry-run: validates without writing or calling hyprctl reload",
            r_dry.returncode == 0
            and not os.path.exists(os.path.join(cfg_home, "demiarch", "hyprland-settings.json"))
            and "reload" not in open(log_file).read(),
        )

        # Real set persists atomically and calls hyprctl reload
        r_set = subprocess.run(
            [sys.executable, SCRIPT_PY, "set", "layout:single_window_aspect_ratio", "16,9"],
            env=env, capture_output=True, text=True,
        )
        json_p = os.path.join(cfg_home, "demiarch", "hyprland-settings.json")
        lua_p = os.path.join(cfg_home, "demiarch", "hyprland-settings.lua")
        leftovers = [f for f in os.listdir(os.path.dirname(json_p)) if f.startswith(".hyprland-settings.")]
        check(
            "cli set: atomic write, no temp leftovers, calls hyprctl reload",
            r_set.returncode == 0
            and os.path.isfile(json_p)
            and os.path.isfile(lua_p)
            and not leftovers
            and "reload" in open(log_file).read(),
        )

        # Reset single option and reset --category
        subprocess.run([sys.executable, SCRIPT_PY, "set", "general:border_size", "3"], env=env, check=True, capture_output=True)
        subprocess.run([sys.executable, SCRIPT_PY, "reset", "--category", "layout"], env=env, check=True, capture_output=True)
        saved = json.load(open(json_p, "r", encoding="utf-8"))
        check("cli reset --category: removes only that category", saved == {"general:border_size": 3}, str(saved))

        # Symlink refusal on json file, lua file, and config dir
        victim = os.path.join(tmp, "victim")
        open(victim, "w").write("SAFE")
        os.unlink(json_p)
        os.symlink(victim, json_p)
        r_sym_json = subprocess.run(
            [sys.executable, SCRIPT_PY, "set", "general:border_size", "2"],
            env=env, capture_output=True, text=True,
        )
        check(
            "security: refuses symlinked hyprland-settings.json and leaves target untouched",
            r_sym_json.returncode != 0 and open(victim).read() == "SAFE",
        )
        os.unlink(json_p)

        os.unlink(lua_p)
        os.symlink(victim, lua_p)
        r_sym_lua = subprocess.run(
            [sys.executable, SCRIPT_PY, "set", "general:border_size", "2"],
            env=env, capture_output=True, text=True,
        )
        check(
            "security: refuses symlinked hyprland-settings.lua and leaves target untouched",
            r_sym_lua.returncode != 0 and open(victim).read() == "SAFE",
        )

        # Symlinked demiarch dir
        shutil.rmtree(os.path.join(cfg_home, "demiarch"))
        target_dir = os.path.join(tmp, "elsewhere")
        os.makedirs(target_dir)
        os.symlink(target_dir, os.path.join(cfg_home, "demiarch"))
        r_sym_dir = subprocess.run(
            [sys.executable, SCRIPT_PY, "set", "general:border_size", "2"],
            env=env, capture_output=True, text=True,
        )
        check(
            "security: refuses symlinked ~/.config/demiarch directory",
            r_sym_dir.returncode != 0 and not os.listdir(target_dir),
        )


def test_gui_headless():
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=os.path.join(tmp, ".config"))
        env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        gui_probe = f"""
import importlib.machinery, importlib.util, json, os
loader = importlib.machinery.SourceFileLoader("hs_gui", {json.dumps(SCRIPT_PY)})
spec = importlib.util.spec_from_loader(loader.name, loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)

ctrl, Gtk = mod.create_window()
def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()
pump()

assert len(ctrl.cat_rows) == 22, f"expected 22 categories, got {{len(ctrl.cat_rows)}}"

# Check UI proximity rule: every rendered card starts with a header box + separator
cards = ctrl.opt_box.get_children()
assert len(cards) >= 1
for card in cards:
    children = card.get_children()
    assert len(children) >= 3
    assert isinstance(children[0], Gtk.Box)
    assert isinstance(children[1], Gtk.Separator)

# Search filter finds layout:single_window_aspect_ratio
ctrl.search_entry.set_text("single_window_aspect_ratio")
pump()
opts = ctrl.filtered_options()
assert any(o["key"] == "layout:single_window_aspect_ratio" for o in opts), f"search missed aspect ratio: {{opts}}"

# Clear search and switch category to layout
ctrl.search_entry.set_text("")
ctrl.cat_list.select_row(ctrl.cat_rows["layout"])
pump()
assert ctrl.active_category == "layout"

# Apply an option, verify modified-only filter, then reset
ctrl.apply_option("layout:single_window_aspect_ratio", [16, 9])
pump()
assert "layout:single_window_aspect_ratio" in ctrl.overrides
ctrl.mod_toggle.set_active(True)
pump()
assert [o["key"] for o in ctrl.filtered_options()] == ["layout:single_window_aspect_ratio"]

ctrl.on_reset_all(None)
pump()
assert ctrl.overrides == {{}}
ctrl.win.destroy()
print("GUI_OK")
"""
        cmd = [sys.executable, "-c", gui_probe]
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", *cmd]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        check(
            "gui headless (xvfb-run): GTK3 window, 22 categories, search, apply, modified filter, reset, card header rule",
            res.returncode == 0 and "GUI_OK" in res.stdout,
            (res.stderr or res.stdout).strip()[-400:],
        )


def test_wiring():
    # Desktop file validity & #252 rules
    if shutil.which("desktop-file-validate"):
        r_dfv = subprocess.run(["desktop-file-validate", DESKTOP_FILE], capture_output=True, text=True)
        check("wiring: demiarch-hyprland.desktop passes desktop-file-validate", r_dfv.returncode == 0, r_dfv.stderr)
    df_txt = open(DESKTOP_FILE, "r", encoding="utf-8").read()
    check(
        "wiring: desktop entry has GenericName=Settings, action=hyprland-settings.sh, no demiarch in Comment/Keywords",
        "GenericName=Settings" in df_txt
        and "X-demiArch-Action=hyprland-settings.sh" in df_txt
        and not any(
            "demiarch" in line.lower()
            for line in df_txt.splitlines()
            if line.startswith(("Comment=", "Keywords="))
        ),
    )

    # hyprland.lua requires user-settings
    hl_txt = open(HYPRLAND_LUA, "r", encoding="utf-8").read()
    check("wiring: hyprland.lua loads user-settings", 'require("user-settings")' in hl_txt)

    # Both floating and tiling profile.conf link all 4 files
    required_links = (
        "shared/hypr/hyprland-settings.sh:hypr/hyprland-settings.sh",
        "shared/hypr/hyprland-settings.py:hypr/hyprland-settings.py",
        "shared/hypr/hyprland-settings-schema.json:hypr/hyprland-settings-schema.json",
        "shared/hypr/user-settings.lua:hypr/user-settings.lua",
    )
    for profile in ("floating", "tiling"):
        p_txt = open(os.path.join(CORE_DIR, "desktops", profile, "profile.conf"), "r", encoding="utf-8").read()
        check(
            f"wiring: {profile}/profile.conf links all 4 hyprland-settings files",
            all(lnk in p_txt for lnk in required_links),
        )

    # settings.sh list includes hyprland
    r_list = subprocess.run(["bash", os.path.join(HYPR_DIR, "settings.sh"), "list"], capture_output=True, text=True)
    ids = [line.split("\t")[0] for line in r_list.stdout.splitlines() if line]
    check("wiring: settings.sh list includes hyprland", "hyprland" in ids, str(ids))


def main():
    mod = load_module()
    test_schema(mod)
    test_validation_and_escaping(mod)
    test_lua_execution(mod)
    test_persistence_symlinks_and_hyprctl(mod)
    test_gui_headless()
    test_wiring()
    print(f"Passed: {passed}, Failed: {failed}, Total: {passed + failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
