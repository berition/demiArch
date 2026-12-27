#!/usr/bin/env python3
"""Tests for #517: the generated demiarch Xcursor theme for XWayland and legacy apps.

Covers cursor.sh generate / cursor-theme-gen.sh (build, theme, symlinks, index.theme,
symlink safety), the matugen post-hook and install/converge wiring, and the default theme
logic in cursor-settings.py and user-settings.lua. Everything runs in a temporary HOME.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.dirname(TESTS_DIR)
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
CURSOR_SH = os.path.join(HYPR_DIR, "cursor.sh")
GEN_SH = os.path.join(HYPR_DIR, "cursor-theme-gen.sh")
USER_SETTINGS = os.path.join(HYPR_DIR, "user-settings.lua")
MATUGEN = os.path.join(CORE_DIR, "desktops", "shared", "matugen", "config.toml")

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


class Home:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-517-", dir="/workspace")
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config")
        self.data = os.path.join(self.home, ".local", "share")
        for d in (self.home, self.cfg, self.data):
            os.makedirs(d)

    @property
    def theme(self):
        return os.path.join(self.data, "icons", "demiarch")

    def env(self, **extra):
        env = dict(os.environ)
        env.update(HOME=self.home, XDG_CONFIG_HOME=self.cfg, XDG_DATA_HOME=self.data)
        env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        env.update(extra)
        return env

    def generate(self, *args, **extra):
        return subprocess.run(["bash", CURSOR_SH, "generate", *args], env=self.env(**extra),
                              capture_output=True, text=True, timeout=180)

    def cursor(self, *args):
        return subprocess.run(["bash", CURSOR_SH, *args], env=self.env(),
                              capture_output=True, text=True, timeout=60)

    def status(self):
        res = self.cursor("status", "--json")
        try:
            return json.loads(res.stdout)
        except ValueError:
            return {}

    def write_overrides(self, data):
        d = os.path.join(self.cfg, "demiarch")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "hyprland-settings.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)

    def lua_envs(self, with_overrides_lua=None):
        """Run user-settings.lua and return the hl.env values it sets (after visuals.lua's Adwaita)."""
        if with_overrides_lua is not None:
            d = os.path.join(self.cfg, "demiarch")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "hyprland-settings.lua"), "w", encoding="utf-8") as fh:
                fh.write(with_overrides_lua)
        script = r'''
local envs = { XCURSOR_THEME = "Adwaita", HYPRCURSOR_THEME = "Adwaita" }
hl = setmetatable({
  env = function(k, v) envs[k] = v end,
}, { __index = function() return function() end end })
assert(loadfile(arg[1]))()
print(envs.XCURSOR_THEME .. " " .. envs.HYPRCURSOR_THEME)
'''
        res = subprocess.run(["lua", "-", USER_SETTINGS], input=script, env=self.env(),
                             capture_output=True, text=True, timeout=30)
        return res.stdout.strip(), res.stderr.strip()

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def xcursor_sizes(path):
    with open(path, "rb") as fh:
        d = fh.read()
    if d[:4] != b"Xcur":
        return None
    n = struct.unpack_from("<I", d, 12)[0]
    return [struct.unpack_from("<I", d, 16 + 12 * i + 4)[0] for i in range(n)]


def setup_converge(home, dry=False):
    script = 'source "$1/lib/common.sh"; source "$1/lib/desktop.sh"; desktop_cursor_setup'
    env = home.env()
    if dry:
        env["DEMIARCH_DRY_RUN"] = "1"
    return subprocess.run(["bash", "-c", script, "setup", CORE_DIR], env=env,
                          capture_output=True, text=True, timeout=180)


def main():
    h = Home()
    try:
        # ── generate ──
        res = h.generate()
        cache = os.path.join(h.data, "demiarch", "cursor-gen", "demiarch-cursor-gen")
        check("cursor.sh generate: builds the generator into ~/.local/share/demiarch/cursor-gen",
              res.returncode == 0 and os.access(cache, os.X_OK), res.stderr)
        theme = h.theme
        check("cursor.sh generate: writes ~/.local/share/icons/demiarch with index.theme",
              os.path.isfile(os.path.join(theme, "index.theme")))
        index = open(os.path.join(theme, "index.theme"), encoding="utf-8").read() if os.path.isdir(theme) else ""
        check("index.theme: Name=demiarch and Inherits=Adwaita",
              "Name=demiarch" in index and "Inherits=Adwaita" in index, index)
        cursors = os.path.join(theme, "cursors")
        shapes = ["default", "text", "pointer", "ew-resize", "ns-resize", "nesw-resize", "nwse-resize",
                  "move", "grab", "grabbing", "crosshair", "not-allowed", "wait"]
        check("theme: every demiarch-cursor shape is an Xcursor file with sizes 24/32/48/64",
              all(xcursor_sizes(os.path.join(cursors, s)) == [24, 32, 48, 64] for s in shapes))
        aliases = {"left_ptr": "default", "hand2": "pointer", "xterm": "text",
                   "sb_v_double_arrow": "ns-resize", "sb_h_double_arrow": "ew-resize",
                   "fleur": "move", "watch": "wait"}
        check("theme: standard Xcursor alias symlinks point at the matching shape",
              all(os.path.islink(os.path.join(cursors, a)) and os.readlink(os.path.join(cursors, a)) == t
                  for a, t in aliases.items()))
        check("theme: nwse-resize and nesw-resize are present",
              os.path.exists(os.path.join(cursors, "nwse-resize")) and os.path.exists(os.path.join(cursors, "nesw-resize")))
        check("theme: no staging folders left in the icons folder",
              not any(n.startswith(".demiarch-cursor-") for n in os.listdir(os.path.dirname(theme))))
        listed = h.cursor("list", "--json")
        check("cursor.sh list: the generated demiarch theme is listed as an Xcursor theme",
              '"name": "demiarch"' in listed.stdout and "xcursor" in listed.stdout, listed.stdout[:300])

        # palette change is reflected
        before = open(os.path.join(cursors, "default"), "rb").read()
        os.makedirs(os.path.join(h.cfg, "waybar"), exist_ok=True)
        with open(os.path.join(h.cfg, "waybar", "colors.css"), "w", encoding="utf-8") as fh:
            fh.write("@define-color primary #ff2000;\n@define-color surface #101010;\n")
        res = h.generate()
        after = open(os.path.join(cursors, "default"), "rb").read()
        check("generate: a new matugen palette changes the generated pixels", res.returncode == 0 and before != after)

        # symlink safety
        outside = os.path.join(h.tmp, "outside")
        os.makedirs(outside)
        shutil.rmtree(theme)
        os.symlink(outside, theme)
        res = h.generate()
        check("generate: refuses a symlinked ~/.local/share/icons/demiarch",
              res.returncode != 0 and os.path.islink(theme) and not os.listdir(outside), res.stderr)
        os.unlink(theme)

        h2 = Home()
        try:
            real = os.path.join(h2.tmp, "real-local")
            os.makedirs(real)
            shutil.rmtree(os.path.join(h2.home, ".local"))
            os.symlink(real, os.path.join(h2.home, ".local"))
            res = h2.generate()
            check("generate: refuses a symlinked ~/.local above the theme",
                  res.returncode != 0 and not os.path.exists(os.path.join(real, "share", "icons", "demiarch")),
                  res.stderr)
        finally:
            h2.cleanup()

        # ── wiring ──
        toml = open(MATUGEN, encoding="utf-8").read()
        waybar = toml.split("[templates.waybar]", 1)[1].split("\n[", 1)[0]
        check("matugen: the waybar colors.css post-hook regenerates the demiarch theme",
              "cursor.sh\" generate" in waybar and "post_hook" in waybar, waybar)
        check("matugen: the hook does not force --palette, so it reads the palette like demiarch-cursor",
              not any("--palette" in line for line in waybar.splitlines() if line.startswith("post_hook")))
        check("matugen: the existing bar reload stays in the waybar post-hook", "pkill -USR2" in waybar)
        desktop = open(os.path.join(CORE_DIR, "lib", "desktop.sh"), encoding="utf-8").read()
        body = desktop.split("desktop_cursor_setup() {", 1)[1].split("\n}\n", 1)[0]
        check("install/converge: desktop_cursor_setup runs cursor-theme-gen.sh as the account",
              "cursor-theme-gen.sh" in body and "user_home_as_account" in body and "user_home_guard" in body)
        check("wrapper: cursor-theme-gen.sh is executable or readable next to cursor.sh", os.path.isfile(GEN_SH))

        h3 = Home()
        try:
            res = setup_converge(h3, dry=True)
            check("converge dry run: says it would write the theme and writes nothing",
                  res.returncode == 0 and "would write the demiarch cursor theme" in res.stdout
                  and not os.path.exists(h3.theme), res.stdout + res.stderr)
            res = setup_converge(h3)
            check("install/converge: desktop_cursor_setup writes the demiarch theme",
                  res.returncode == 0 and os.path.isfile(os.path.join(h3.theme, "index.theme")),
                  res.stdout + res.stderr)
        finally:
            h3.cleanup()

        # ── default theme logic ──
        h4 = Home()
        try:
            st = h4.status()
            check("settings: without the generated theme the default stays Adwaita", st.get("theme") == "Adwaita", json.dumps(st))
            envs, err = h4.lua_envs()
            check("user-settings.lua: without the generated theme XCURSOR_THEME stays Adwaita",
                  envs == "Adwaita Adwaita", envs + err)

            res = h4.generate()
            st = h4.status()
            check("settings: demiarch-cursor on, no theme chosen, theme installed -> demiarch",
                  res.returncode == 0 and st.get("theme") == "demiarch", json.dumps(st))
            envs, err = h4.lua_envs()
            check("user-settings.lua: demiarch-cursor on, no theme chosen -> XCURSOR_THEME demiarch",
                  envs == "demiarch demiarch", envs + err)
            res = h4.cursor("apply")
            envd = os.path.join(h4.cfg, "environment.d", "90-demiarch-cursor.conf")
            gtk = os.path.join(h4.cfg, "gtk-3.0", "settings.ini")
            check("cursor.sh apply: environment.d and GTK use demiarch",
                  os.path.isfile(envd) and "XCURSOR_THEME=demiarch" in open(envd).read()
                  and os.path.isfile(gtk) and "gtk-cursor-theme-name=demiarch" in open(gtk).read(),
                  res.stdout + res.stderr)

            # explicit override wins
            os.makedirs(os.path.join(h4.data, "icons", "Mine", "cursors"))
            open(os.path.join(h4.data, "icons", "Mine", "index.theme"), "w").close()
            res = h4.cursor("set", "theme", "Mine")
            st = h4.status()
            envs, err = h4.lua_envs(with_overrides_lua='hl.env("XCURSOR_THEME", "Mine")\nhl.env("HYPRCURSOR_THEME", "Mine")\n')
            check("settings: a chosen theme overrides demiarch while demiarch-cursor is on",
                  res.returncode == 0 and st.get("theme") == "Mine" and envs == "Mine Mine", json.dumps(st) + envs + err)

            h4.cursor("reset", "theme")
            st = h4.status()
            check("settings: resetting the theme goes back to demiarch while demiarch-cursor is on",
                  st.get("theme") == "demiarch", json.dumps(st))

            # turning demiarch-cursor off falls back
            h4.cursor("set", "enabled", "off")
            st = h4.status()
            lua = open(h4.lua_path if hasattr(h4, "lua_path") else os.path.join(h4.cfg, "demiarch", "hyprland-settings.lua")).read()
            envs, err = h4.lua_envs(with_overrides_lua=lua)
            check("settings: turning demiarch-cursor off falls back to Adwaita",
                  st.get("theme") == "Adwaita" and st.get("enabled") is False and envs == "Adwaita Adwaita",
                  json.dumps(st) + envs + err)
            envd_text = open(envd).read()
            check("cursor.sh apply: turning demiarch-cursor off writes Adwaita to environment.d",
                  "XCURSOR_THEME=Adwaita" in envd_text, envd_text)

            h4.cursor("set", "theme", "Mine")
            st = h4.status()
            check("settings: demiarch-cursor off keeps a chosen theme", st.get("theme") == "Mine", json.dumps(st))
            h4.cursor("set", "enabled", "on")
            st = h4.status()
            check("settings: turning demiarch-cursor back on keeps the chosen theme", st.get("theme") == "Mine", json.dumps(st))
            h4.cursor("reset", "theme")
            h4.cursor("reset", "enabled")
            st = h4.status()
            check("settings: reset all cursor choices returns to demiarch while demiarch-cursor is on",
                  st.get("theme") == "demiarch" and st.get("enabled") is True, json.dumps(st))
        finally:
            h4.cleanup()
    finally:
        h.cleanup()
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
