#!/usr/bin/env python3
"""Tests for Issue #326: full centered GTK3 windows for Notifications, Windows, and Update channel."""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HYPR = os.path.join(REPO, "desktops", "shared", "hypr")


class SettingsWindows326Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-326-")
        self.cfg = os.path.join(self.tmp, ".config")
        self.state = os.path.join(self.tmp, ".local", "state")
        self.destdir = os.path.join(self.tmp, "dest")
        os.makedirs(os.path.join(self.cfg, "demiarch"), exist_ok=True)
        os.makedirs(os.path.join(self.cfg, "swaync"), exist_ok=True)
        os.makedirs(os.path.join(self.state, "demiarch"), exist_ok=True)
        os.makedirs(os.path.join(self.destdir, "etc", "demiarch"), exist_ok=True)
        shutil.copy(
            os.path.join(REPO, "desktops", "shared", "swaync", "config.json"),
            os.path.join(self.cfg, "swaync", "config.json"),
        )
        self.env = os.environ.copy()
        self.env.update({
            "HOME": self.tmp,
            "XDG_CONFIG_HOME": self.cfg,
            "XDG_STATE_HOME": self.state,
            "DEMIARCH_DESTDIR": self.destdir,
            "DEMIARCH_COMMAND": os.path.join(REPO, "bin", "demiarch"),
        })
        runtime = os.path.join(self.tmp, "run")
        os.makedirs(runtime, mode=0o700, exist_ok=True)
        self.env["XDG_RUNTIME_DIR"] = runtime
        self.env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        self.env.pop("DEMIARCH_ROFI_ANCHOR", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_notifications_dump_and_persistence(self):
        res = subprocess.run(
            ["bash", os.path.join(HYPR, "notifications.sh"), "settings", "--dump"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        data = json.loads(res.stdout)
        self.assertEqual(data["position"], "bottom-right")
        self.assertEqual(len(data["positions"]), 6)

        subprocess.run(
            ["bash", os.path.join(HYPR, "notifications.sh"), "set", "top-left"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        res2 = subprocess.run(
            ["python3", os.path.join(HYPR, "notifications-settings.py"), "--dump"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        data2 = json.loads(res2.stdout)
        self.assertEqual(data2["position"], "top-left")
        self.assertEqual(data2["positionX"], "left")
        self.assertEqual(data2["positionY"], "top")

    def test_windows_dump_and_persistence(self):
        with open(os.path.join(self.state, "demiarch", "desktop-mode"), "w", encoding="utf-8") as fh:
            fh.write("floating\n")
        res = subprocess.run(
            ["bash", os.path.join(HYPR, "windows.sh"), "settings", "--dump"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        data = json.loads(res.stdout)
        self.assertEqual(data["title_bars"], "floating")
        self.assertEqual(data["focus_on_hover"], "tiling")
        self.assertEqual(data["mode"], "floating")
        self.assertEqual(data["follow_mouse"], 2)
        self.assertTrue(data["title_bars_active"])
        self.assertNotIn("follow_dragged_window", data)

        subprocess.run(
            ["bash", os.path.join(HYPR, "windows.sh"), "set", "focus-on-hover", "both"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        res2 = subprocess.run(
            ["python3", os.path.join(HYPR, "windows-settings.py"), "--dump"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        data2 = json.loads(res2.stdout)
        self.assertEqual(data2["focus_on_hover"], "both")
        self.assertEqual(data2["follow_mouse"], 1)
        self.assertTrue(data2["focus_on_hover_active"])

    def test_channel_dump_and_persistence(self):
        res = subprocess.run(
            ["bash", os.path.join(HYPR, "channel.sh"), "settings", "--dump"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        data = json.loads(res.stdout)
        self.assertEqual(data["current"], "main")
        self.assertTrue(data["can_write"])
        self.assertEqual([c["id"] for c in data["channels"]], ["main", "staging"])

        subprocess.run(
            ["bash", os.path.join(HYPR, "channel.sh"), "set", "staging"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        res2 = subprocess.run(
            ["python3", os.path.join(HYPR, "channel-settings.py"), "--dump"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        data2 = json.loads(res2.stdout)
        self.assertEqual(data2["current"], "staging")

    def test_settings_hub_launches_without_anchor_or_env_anchor(self):
        desk = os.path.join(self.tmp, "desk")
        os.makedirs(os.path.join(desk, "hypr"), exist_ok=True)
        shutil.copytree(
            os.path.join(REPO, "desktops", "shared", "settings-apps"),
            os.path.join(desk, "settings-apps"),
        )
        shutil.copy(os.path.join(HYPR, "settings.sh"), os.path.join(desk, "hypr", "settings.sh"))
        log = os.path.join(self.tmp, "launch.log")
        for script_name in ("notifications.sh", "windows.sh", "channel.sh"):
            p = os.path.join(desk, "hypr", script_name)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(
                    "#!/usr/bin/env bash\n"
                    + f'printf "%s|args=%s|env=%s\\n" "{script_name}" "$*" "${{DEMIARCH_ROFI_ANCHOR:-}}" >> "{log}"\n'
                )
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)

        with open(os.path.join(desk, "hypr", "settings-window.py"), "w", encoding="utf-8") as fh:
            fh.write("import os, sys\n")
            fh.write("with open(" + repr(log) + ", \"a\") as out:\n")
            fh.write("    out.write(\"settings-window.py|args=\" + \" \".join(sys.argv[1:]) + \"|env=\" + os.environ.get(\"DEMIARCH_ROFI_ANCHOR\", \"\") + \"\\n\")\n")
        env = self.env.copy()
        env["DEMIARCH_ROFI_ANCHOR"] = "southwest"
        for app_id in ("notifications", "windows"):
            subprocess.run(
                ["bash", os.path.join(desk, "hypr", "settings.sh"), "--anchor", "northwest", "launch", app_id],
                env=env, capture_output=True, text=True, check=True,
            )

        with open(log, encoding="utf-8") as fh:
            lines = [line.strip() for line in fh if line.strip()]
        self.assertEqual(lines, [
            "settings-window.py|args=notifications|env=",
            "settings-window.py|args=windows|env=",
        ])

    def test_bar_corner_popups_preserved(self):
        for cmd, menu_id, anchor, min_rows in (
            ([os.path.join(HYPR, "channel.sh"), "--anchor", "southeast", "--dry-run", "--json"], "channel", "southeast", 2),
            ([os.path.join(HYPR, "notifications.sh"), "--anchor", "northwest", "--dry-run", "--json"], "notifications", "northwest", 6),
            ([os.path.join(HYPR, "windows.sh"), "--anchor", "northwest", "--dry-run", "--json"], "windows", "northwest", 2),
        ):
            res = subprocess.run(["bash", *cmd], env=self.env, capture_output=True, text=True, check=True)
            spec = json.loads(res.stdout)
            self.assertEqual(spec["menu_id"], menu_id)
            self.assertEqual(spec["anchor"], anchor)
            self.assertGreaterEqual(spec["item_count"], min_rows)

    def test_profiles_symlink_all_new_windows(self):
        for mode in ("floating", "tiling"):
            path = os.path.join(REPO, "desktops", mode, "profile.conf")
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            for fname in ("notifications-settings.py", "windows-settings.py", "channel.sh", "channel-settings.py", "apps.sh", "apps-settings.py"):
                self.assertIn(f"shared/hypr/{fname}:hypr/{fname}", text)

    def test_xvfb_gtk3_windows_interactive(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        helper = os.path.join(self.tmp, "gtk_check.py")
        script = (
            "import importlib.util, os, sys\n"
            f"sys.path.insert(0, {HYPR!r})\n"
            "import gi\n"
            'gi.require_version("Gtk", "3.0")\n'
            "from gi.repository import GLib, Gtk, Pango\n"
            "import demiarch_gtk as dg\n"
            "dg.init()\n"
            "def load(n, f):\n"
            f"    s = importlib.util.spec_from_file_location(n, os.path.join({HYPR!r}, f))\n"
            "    m = importlib.util.module_from_spec(s)\n"
            "    s.loader.exec_module(m)\n"
            "    return m\n"
            'nm = load("ns", "notifications-settings.py")\n'
            "na = nm.NotificationsSettings(dg, Gtk, Pango)\n"
            "assert isinstance(na.win, dg.SettingsWindow)\n"
            'na.position_buttons["top-right"].clicked()\n'
            'assert nm.read_settings()["position"] == "top-right"\n'
            "na.on_reset()\n"
            'assert nm.read_settings()["position"] == "bottom-right"\n'
            "na.win.destroy()\n"
            'wm = load("ws", "windows-settings.py")\n'
            "wa = wm.WindowsSettings(dg, Gtk)\n"
            "assert isinstance(wa.win, dg.SettingsWindow)\n"
            'wa.tb_rows["both"].clicked()\n'
            'wa.fh_rows["never"].clicked()\n'
            'bar = load("bs", "bar-settings.py")\n'
            'bar.run_script(["set", "follow_dragged_window", "always"])\n'
            "st = wm.read_settings()\n"
            'assert st["title_bars"] == "both" and st["focus_on_hover"] == "never"\n'
            'assert "follow_dragged_window" not in st\n'
            "wa.on_reset()\n"
            "st2 = wm.read_settings()\n"
            'assert st2["title_bars"] == "floating" and st2["focus_on_hover"] == "tiling"\n'
            'assert bar.read_settings()["follow_dragged_window"] == "always"\n'
            "wa.win.destroy()\n"
            'cm = load("cs", "channel-settings.py")\n'
            "ca = cm.ChannelSettings(dg, Gtk, GLib)\n"
            "assert isinstance(ca.win, dg.SettingsWindow)\n"
            'assert ca.current == "main" and len(ca.switch_buttons) == 1\n'
            "ca.win.destroy()\n"
            'print("GTK3_OK")\n'
        )
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(script)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x960x24", "python3", helper],
            env=self.env, capture_output=True, text=True, check=True,
        )
        self.assertIn("GTK3_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
