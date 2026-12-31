#!/usr/bin/env python3
# The app launcher shows one Settings entry and leaves out the individual settings pages;
# Super+Ctrl+Space opens Settings in both desktop modes (demiArch #604, #661). No Hyprland, no windows.
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

os.environ["DEMIARCH_NO_GTK"] = "1"

CORE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DESKTOPS = os.path.join(CORE, "desktops")
HYPR = os.path.join(DESKTOPS, "shared", "hypr")

spec = importlib.util.spec_from_file_location("app_launcher_604", os.path.join(HYPR, "app-launcher.py"))
mod = importlib.util.module_from_spec(spec)
sys.modules["app_launcher_604"] = mod
spec.loader.exec_module(mod)
DEFAULT_REGISTRY = mod.SETTINGS_REGISTRY
SETTINGS_ID = "demiarch-launcher-settings.desktop"


def desktop(name, extra=""):
    return "[Desktop Entry]\nType=Application\nName=%s\nExec=true\n%s" % (name, extra)


class LauncherSettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.desk = os.path.join(self.tmp.name, "shared")
        self.registry = os.path.join(self.desk, "settings-apps")
        self.apps = os.path.join(self.tmp.name, "applications")
        os.makedirs(os.path.join(self.desk, "hypr"))
        shutil.copytree(os.path.join(DESKTOPS, "shared", "settings-apps"), self.registry)
        shutil.copy(os.path.join(HYPR, "settings.sh"), os.path.join(self.desk, "hypr", "settings.sh"))
        shutil.copy(os.path.join(HYPR, "menu-helper.sh"), os.path.join(self.desk, "hypr", "menu-helper.sh"))
        os.makedirs(self.apps)
        for name in os.listdir(self.registry):
            os.symlink(os.path.join(self.registry, name), os.path.join(self.apps, name))
        self.write(self.apps, "browser.desktop", desktop("Browser"))
        self.write(self.apps, "demiarch-custom.desktop", desktop("Sound"))
        patcher = mock.patch.object(mod, "SETTINGS_REGISTRY", self.registry)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, directory, name, text):
        with open(os.path.join(directory, name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def visible(self):
        return {a.desktop_id for a in mod.discover_apps([self.apps], env={})}

    def hub(self):
        env = dict(os.environ, HOME=self.tmp.name)
        out = subprocess.run(
            ["bash", os.path.join(self.desk, "hypr", "settings.sh"), "list"],
            check=True, capture_output=True, text=True, env=env, timeout=10,
        ).stdout
        return {"demiarch-%s.desktop" % line.split("\t")[0] for line in out.splitlines()}

    def test_default_registry_is_beside_the_launcher(self):
        self.assertEqual(
            os.path.realpath(DEFAULT_REGISTRY),
            os.path.realpath(os.path.join(DESKTOPS, "shared", "settings-apps")),
        )
        with mock.patch.object(mod, "SETTINGS_REGISTRY", DEFAULT_REGISTRY):
            self.assertEqual(
                {os.path.basename(p) for p in mod.settings_hub_files()},
                self.hub(),
            )

    def test_hides_every_hub_entry_and_keeps_other_apps(self):
        hub = self.hub()
        self.assertTrue(hub)
        self.assertEqual(self.visible(), {"browser.desktop", "demiarch-custom.desktop", SETTINGS_ID})
        self.assertEqual(
            {os.path.basename(p) for p in mod.settings_hub_files()}, hub
        )
        apps = mod.discover_apps([self.apps], env={})
        self.assertEqual(
            [a.desktop_id for a in mod.rank_apps(apps, "microphone")],
            [SETTINGS_ID],
        )
        self.assertTrue(os.path.islink(os.path.join(self.apps, "demiarch-sound.desktop")))

    def test_exactly_one_settings_entry_opens_the_settings_window(self):
        apps = mod.discover_apps([self.apps], env={})
        entries = [a for a in apps if a.name == "Settings" or "settings.sh" in a.exec_raw]
        self.assertEqual(len(entries), 1, entries)
        entry = entries[0]
        self.assertEqual(entry.desktop_id, SETTINGS_ID)
        expected = ["bash", os.path.join(os.path.realpath(HYPR), "settings.sh"), "window"]
        self.assertEqual(mod.expand_exec_command(entry), expected)
        calls = []
        self.assertTrue(mod.launch_app(entry, popen_fn=lambda argv, **kw: calls.append(argv)))
        self.assertEqual(calls, [expected])
        self.assertEqual(
            [a.desktop_id for a in mod.rank_apps(apps, "settings") if a.name == "Settings"],
            [SETTINGS_ID],
        )
        # Typing a page name or a page's keyword never lists that page.
        for query in ("microphone", "Wallpaper Manager", "Login Screen", "Screensaver", "Keys / Cheatsheet"):
            with self.subTest(query=query):
                found = {a.desktop_id for a in mod.rank_apps(apps, query)}
                self.assertFalse(found & self.hub(), (query, found))


    def test_page_words_find_settings_and_open_the_matching_page(self):
        apps = mod.discover_apps([self.apps], env={})
        settings = next(a for a in apps if a.desktop_id == SETTINGS_ID)
        expected = {
            "title bars": "windows",
            "display": "displays",
            "monitor": "displays",
            "sound": "sound",
            "wallpaper": "wallpaper",
        }
        hub = self.hub()
        for query, page in expected.items():
            with self.subTest(query=query):
                ranked = mod.rank_apps(apps, query)
                self.assertTrue(ranked, query)
                self.assertEqual(ranked[0].desktop_id, SETTINGS_ID)
                self.assertFalse({a.desktop_id for a in ranked} & hub, query)
                self.assertEqual(mod.settings_page_for_query(query, settings.settings_targets), page)
                calls = []
                self.assertTrue(mod.launch_app(
                    settings, popen_fn=lambda argv, **kw: calls.append(argv), query=query))
                self.assertEqual(calls, [[
                    "bash", os.path.join(os.path.realpath(HYPR), "settings.sh"), "window", page,
                ]])
        calls = []
        mod.launch_app(settings, popen_fn=lambda argv, **kw: calls.append(argv), query="settings")
        self.assertEqual(calls, [[
            "bash", os.path.join(os.path.realpath(HYPR), "settings.sh"), "window",
        ]])

    def test_follows_registry_changes(self):
        before = mod.apps_dir_signature([self.apps])
        new = os.path.join(self.registry, "demiarch-new-tool.desktop")
        self.write(self.registry, "demiarch-new-tool.desktop", desktop("New Tool", "X-demiArch-Action=new.sh\n"))
        # Use a different link name to prove that the registry file itself is matched.
        os.symlink(new, os.path.join(self.apps, "alias.desktop"))
        self.assertNotEqual(before, mod.apps_dir_signature([self.apps]))
        self.assertIn("demiarch-new-tool.desktop", self.hub())
        self.assertNotIn("alias.desktop", self.visible())

        before = mod.apps_dir_signature([self.apps])
        self.write(self.registry, "demiarch-new-tool.desktop",
                   desktop("New Tool", "Hidden=true\nX-demiArch-Action=new.sh\n"))
        self.assertNotEqual(before, mod.apps_dir_signature([self.apps]))
        self.assertNotIn("demiarch-new-tool.desktop", self.hub())
        self.assertNotIn(os.path.realpath(new), mod.settings_hub_files())

    def test_entries_not_in_hub_remain_visible(self):
        extra = {
            "demiarch-no-action.desktop": desktop("No Action"),
            "other-tool.desktop": desktop("Other Tool", "X-demiArch-Action=other.sh\n"),
        }
        for name, text in extra.items():
            self.write(self.registry, name, text)
            os.symlink(os.path.join(self.registry, name), os.path.join(self.apps, name))
        self.assertEqual(
            self.visible(),
            {"browser.desktop", "demiarch-custom.desktop", SETTINGS_ID} | set(extra),
        )
        self.assertTrue(set(extra).isdisjoint(self.hub()))

    def test_missing_registry_hides_nothing(self):
        shutil.rmtree(self.registry)
        # Copies still exist as regular applications when there is no registry.
        for name in os.listdir(self.apps):
            if os.path.islink(os.path.join(self.apps, name)):
                os.unlink(os.path.join(self.apps, name))
        self.write(self.apps, "demiarch-sound.desktop", desktop("Custom Sound"))
        self.assertEqual(
            self.visible(),
            {"browser.desktop", "demiarch-custom.desktop", "demiarch-sound.desktop"},
        )


LUA_HARNESS = r"""
local stub
stub = setmetatable({}, {
  __index = function() return stub end,
  __call = function() return stub end,
})
local binds = {}
hl = setmetatable({
  bind = function(key, action)
    binds[#binds + 1] = { key = key, action = action }
  end,
  dsp = setmetatable({
    exec_cmd = function(cmd) return cmd end,
  }, { __index = function() return stub end }),
}, { __index = function() return stub end })

local home = os.getenv("HOME")
package.path = home .. "/.config/hypr/?.lua;" .. package.path
dofile(home .. "/.config/hypr/binds.lua")
dofile(home .. "/.config/hypr/mode.lua")
for _, b in ipairs(binds) do
  print(b.key .. "\t" .. (type(b.action) == "string" and b.action or ""))
end
"""


class SettingsShortcutTest(unittest.TestCase):
    def test_shortcut_opens_hub_in_both_modes(self):
        lua = shutil.which("lua") or shutil.which("lua5.4") or shutil.which("luajit")
        if not lua:
            self.skipTest("lua is not installed")
        scenarios = [("floating", None), ("tiling", None), ("floating", "tiling"), ("tiling", "floating")]
        for installed, saved in scenarios:
            with self.subTest(installed=installed, saved=saved), tempfile.TemporaryDirectory() as home:
                cfg = os.path.join(home, ".config", "hypr")
                os.makedirs(cfg)
                for name in ("binds.lua", "mode-common.lua"):
                    os.symlink(os.path.join(HYPR, name), os.path.join(cfg, name))
                os.symlink(os.path.join(DESKTOPS, installed, "mode.lua"), os.path.join(cfg, "mode.lua"))
                if saved:
                    state = os.path.join(home, ".local", "state", "demiarch")
                    os.makedirs(state)
                    with open(os.path.join(state, "desktop-mode"), "w") as fh:
                        fh.write(saved + "\n")
                harness = os.path.join(home, "harness.lua")
                with open(harness, "w") as fh:
                    fh.write(LUA_HARNESS)
                env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"),
                           XDG_STATE_HOME=os.path.join(home, ".local", "state"))
                env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
                result = subprocess.run([lua, harness], capture_output=True, text=True, env=env, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                normalized = []
                for line in result.stdout.splitlines():
                    key, _, action = line.partition("\t")
                    parts = [p.strip().upper() for p in key.split("+")]
                    mods = {"CONTROL" if p == "CTRL" else p for p in parts}
                    normalized.append((frozenset(mods), action))
                combo = frozenset({"SUPER", "CONTROL", "SPACE"})
                self.assertEqual(
                    [action for key, action in normalized if key == combo],
                    [os.path.join(cfg, "settings.sh") + " window"],
                )
                self.assertEqual(
                    [action for key, action in normalized if key == frozenset({"SUPER", "SPACE"})],
                    [os.path.join(cfg, "launcher.sh")],
                )


    def test_sound_settings_shortcut_opens_the_sound_page(self):
        binds = os.path.join(HYPR, "binds.lua")
        with open(binds, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('hl.bind("SUPER + ALT + A", hl.dsp.exec_cmd(hypr .. "settings.sh window sound"))', text)
        self.assertNotIn('hl.bind("SUPER + ALT + A", hl.dsp.exec_cmd(hypr .. "sound.sh"))', text)
        for mode in ("floating", "tiling"):
            with open(os.path.join(DESKTOPS, mode, "cheatsheet.txt"), encoding="utf-8") as fh:
                sheet = fh.read()
            self.assertRegex(sheet, r"(?m)^\s*Super \+ Alt \+ A\s+sound settings\s*$")

    def test_cheatsheets_list_shortcut(self):
        for mode in ("floating", "tiling"):
            with open(os.path.join(DESKTOPS, mode, "cheatsheet.txt"), encoding="utf-8") as fh:
                text = fh.read()
            self.assertRegex(text, r"(?m)^\s*Super \+ Ctrl \+ Space\s+open Settings\s*$")


if __name__ == "__main__":
    unittest.main()
