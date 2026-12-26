#!/usr/bin/env python3
"""Tests for the native GTK3 + gtk-layer-shell app launcher (app-launcher.py + launcher.sh)."""

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

os.environ["DEMIARCH_NO_GTK"] = "1"

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HYPR_DIR = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr")
APP_LAUNCHER_PATH = os.path.join(HYPR_DIR, "app-launcher.py")
LAUNCHER_SH_PATH = os.path.join(HYPR_DIR, "launcher.sh")


def _load_module():
    spec = importlib.util.spec_from_file_location("app_launcher", APP_LAUNCHER_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["app_launcher"] = mod
    spec.loader.exec_module(mod)
    return mod


mod = _load_module()


def _write_desktop(directory, rel_path, body):
    full = os.path.join(directory, rel_path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(body)
    return full


class TestDesktopDiscovery(unittest.TestCase):
    def test_parses_filters_and_deduplicates_xdg_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_apps = os.path.join(tmp, "user", "applications")
            sys_apps = os.path.join(tmp, "sys", "applications")
            os.makedirs(user_apps)
            os.makedirs(sys_apps)

            # System app overridden by user app of the same ID
            _write_desktop(
                sys_apps,
                "firefox.desktop",
                "[Desktop Entry]\nType=Application\nName=Firefox System\nExec=firefox %u\n",
            )
            _write_desktop(
                user_apps,
                "firefox.desktop",
                "[Desktop Entry]\nType=Application\nName=Firefox User\n"
                "GenericName=Web Browser\nKeywords=web;internet;\nExec=firefox --private %u\n",
            )

            # System app masked by user Hidden=true
            _write_desktop(
                sys_apps,
                "masked.desktop",
                "[Desktop Entry]\nType=Application\nName=Masked App\nExec=masked\n",
            )
            _write_desktop(
                user_apps,
                "masked.desktop",
                "[Desktop Entry]\nType=Application\nName=Masked App\nExec=masked\nHidden=true\n",
            )

            # NoDisplay=true skipped
            _write_desktop(
                sys_apps,
                "nodisplay.desktop",
                "[Desktop Entry]\nType=Application\nName=NoDisplay\nExec=nd\nNoDisplay=true\n",
            )

            # Type=Link skipped
            _write_desktop(
                sys_apps,
                "link.desktop",
                "[Desktop Entry]\nType=Link\nName=Docs\nURL=https://example.com\n",
            )

            # TryExec present vs missing
            _write_desktop(
                sys_apps,
                "present.desktop",
                "[Desktop Entry]\nType=Application\nName=Present\n"
                "TryExec=existing-bin\nExec=existing-bin\n",
            )
            _write_desktop(
                sys_apps,
                "missing.desktop",
                "[Desktop Entry]\nType=Application\nName=Missing\n"
                "TryExec=nonexistent-bin\nExec=nonexistent-bin\n",
            )

            # OnlyShowIn / NotShowIn
            _write_desktop(
                sys_apps,
                "only-hypr.desktop",
                "[Desktop Entry]\nType=Application\nName=Hypr Tool\n"
                "Exec=hyprtool\nOnlyShowIn=Hyprland;\n",
            )
            _write_desktop(
                sys_apps,
                "only-kde.desktop",
                "[Desktop Entry]\nType=Application\nName=KDE Tool\n"
                "Exec=kdetool\nOnlyShowIn=KDE;\n",
            )
            _write_desktop(
                sys_apps,
                "not-hypr.desktop",
                "[Desktop Entry]\nType=Application\nName=Not Hypr\n"
                "Exec=nothypr\nNotShowIn=Hyprland;\n",
            )

            # Subdirectory desktop-file ID
            _write_desktop(
                sys_apps,
                os.path.join("sub", "nested.desktop"),
                "[Desktop Entry]\nType=Application\nName=Nested App\nExec=nested\n",
            )

            def fake_which(cmd):
                return f"/usr/bin/{cmd}" if cmd == "existing-bin" else None

            apps = mod.discover_apps(
                app_dirs=[user_apps, sys_apps],
                env={"XDG_CURRENT_DESKTOP": "Hyprland"},
                which_fn=fake_which,
            )
            by_id = {a.desktop_id: a for a in apps}

            self.assertEqual(
                set(by_id.keys()),
                {"firefox.desktop", "present.desktop", "only-hypr.desktop", "sub-nested.desktop"},
            )
            self.assertEqual(by_id["firefox.desktop"].name, "Firefox User")
            self.assertEqual(by_id["firefox.desktop"].keywords, ("web", "internet"))


class TestExecAndLaunch(unittest.TestCase):
    def test_strips_xdg_field_codes_and_expands_percent(self):
        app = mod.DesktopApp(
            desktop_id="editor.desktop",
            name="My Editor",
            exec_raw='editor --new-window --title=%c --desktop=%k --uri=%u %F %i --fmt=100%%',
            file_path="/usr/share/applications/editor.desktop",
        )
        argv = mod.expand_exec_command(app)
        self.assertEqual(
            argv,
            [
                "editor",
                "--new-window",
                "--title=My Editor",
                "--desktop=/usr/share/applications/editor.desktop",
                "--uri=",
                "--fmt=100%",
            ],
        )

    def test_terminal_true_wraps_with_ghostty(self):
        app = mod.DesktopApp(
            desktop_id="btop.desktop",
            name="btop++",
            exec_raw="btop --utf-force",
            terminal=True,
        )
        argv = mod.expand_exec_command(
            app,
            which_fn=lambda name: "/usr/bin/ghostty" if name == "ghostty" else None,
            env={},
        )
        self.assertEqual(argv, ["/usr/bin/ghostty", "-e", "btop", "--utf-force"])

    def test_sanitized_child_env_strips_layer_shell_preload(self):
        env_only = mod.sanitized_child_env(
            anchor="southwest",
            base_env={"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so.0", "PATH": "/usr/bin"},
        )
        self.assertNotIn("LD_PRELOAD", env_only)
        self.assertEqual(env_only["DEMIARCH_ROFI_ANCHOR"], "southwest")

        env_mixed = mod.sanitized_child_env(
            anchor="center",
            base_env={
                "LD_PRELOAD": "/usr/lib/libfoo.so:/usr/lib/libgtk-layer-shell.so:/usr/lib/libbar.so",
                "PATH": "/usr/bin",
            },
        )
        self.assertEqual(env_mixed["LD_PRELOAD"], "/usr/lib/libfoo.so:/usr/lib/libbar.so")
        self.assertEqual(env_mixed["DEMIARCH_ROFI_ANCHOR"], "center")

    def test_launch_app_uses_detached_popen_and_sanitized_env(self):
        captured = {}

        def fake_popen(argv, **kwargs):
            captured["argv"] = argv
            captured["kwargs"] = kwargs
            return object()

        app = mod.DesktopApp(
            desktop_id="demo.desktop",
            name="Demo",
            exec_raw="demo-bin %U",
        )
        ok = mod.launch_app(
            app,
            anchor="southwest",
            popen_fn=fake_popen,
            base_env={"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so", "HOME": "/tmp"},
        )
        self.assertTrue(ok)
        self.assertEqual(captured["argv"], ["demo-bin"])
        self.assertTrue(captured["kwargs"]["start_new_session"])
        self.assertTrue(captured["kwargs"]["close_fds"])
        self.assertEqual(captured["kwargs"]["stdin"], subprocess.DEVNULL)
        self.assertEqual(captured["kwargs"]["stdout"], subprocess.DEVNULL)
        self.assertEqual(captured["kwargs"]["stderr"], subprocess.DEVNULL)
        self.assertNotIn("LD_PRELOAD", captured["kwargs"]["env"])
        self.assertEqual(captured["kwargs"]["env"]["DEMIARCH_ROFI_ANCHOR"], "southwest")


class TestRankingAndGeometry(unittest.TestCase):
    def test_search_ranking_priority(self):
        apps = [
            mod.DesktopApp("z.desktop", "Zeta", "zeta", comment="mentions code in comment"),
            mod.DesktopApp("k.desktop", "Kilo", "kilo", keywords=("code", "dev")),
            mod.DesktopApp("g.desktop", "Giga", "giga", generic_name="Code Runner"),
            mod.DesktopApp("v.desktop", "Visual Studio Code", "vscode"),
            mod.DesktopApp("c.desktop", "CodeBlocks", "codeblocks"),
            mod.DesktopApp("a.desktop", "Alpha", "alpha"),
        ]
        ranked = [a.name for a in mod.rank_apps(apps, "code")]
        self.assertEqual(
            ranked,
            ["CodeBlocks", "Visual Studio Code", "Giga", "Kilo", "Zeta"],
        )

        # Empty query sorts alphabetically
        all_sorted = [a.name for a in mod.rank_apps(apps, "")]
        self.assertEqual(
            all_sorted,
            ["Alpha", "CodeBlocks", "Giga", "Kilo", "Visual Studio Code", "Zeta"],
        )

    def test_anchor_geometry(self):
        radii_c, edges_c, bottom_c = mod.frame_geometry_for_anchor("center")
        self.assertEqual(radii_c, (16.0, 16.0, 16.0, 16.0))
        self.assertTrue(all(edges_c.values()))
        self.assertFalse(bottom_c)

        radii_sw, edges_sw, bottom_sw = mod.frame_geometry_for_anchor("southwest")
        self.assertEqual(radii_sw, (0.0, 16.0, 6.0, 0.0))
        self.assertFalse(edges_sw["left"])
        self.assertTrue(edges_sw["top"] and edges_sw["right"] and edges_sw["bottom"])
        self.assertTrue(bottom_sw)


class TestLauncherShellContract(unittest.TestCase):
    def _make_mock_env(self, tmp):
        hypr = os.path.join(tmp, "hypr")
        bin_dir = os.path.join(tmp, "bin")
        rt_dir = os.path.join(tmp, "run")
        os.makedirs(hypr)
        os.makedirs(bin_dir)
        os.makedirs(rt_dir)

        shutil.copy2(LAUNCHER_SH_PATH, os.path.join(hypr, "launcher.sh"))
        # Stub app-launcher.py that records args + DEMIARCH_ROFI_ANCHOR and optionally sleeps
        stub = os.path.join(hypr, "app-launcher.py")
        with open(stub, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env python3\n"
                "import os, sys, time\n"
                "log = os.environ['MOCK_LOG']\n"
                "with open(log, 'w') as f:\n"
                "    f.write(f\"anchor={os.environ.get('DEMIARCH_ROFI_ANCHOR', '')}\\n\")\n"
                "    f.write('argv=' + ' '.join(sys.argv[1:]) + '\\n')\n"
                "if os.environ.get('MOCK_STAY_ALIVE') == '1':\n"
                "    pf = os.path.join(os.environ['XDG_RUNTIME_DIR'], f'demiarch-app-launcher.{os.getuid()}.pid')\n"
                "    with open(pf, 'w') as f: f.write(f'{os.getpid()}\\n')\n"
                "    time.sleep(30)\n"
            )
        os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR)

        env = dict(os.environ)
        env["XDG_RUNTIME_DIR"] = rt_dir
        env["MOCK_LOG"] = os.path.join(tmp, "mock.log")
        return os.path.join(hypr, "launcher.sh"), env

    def test_cli_flags_and_anchor_propagation(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher, env = self._make_mock_env(tmp)

            res = subprocess.run([launcher], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(env["MOCK_LOG"], encoding="utf-8") as fh:
                data = fh.read()
            self.assertIn("anchor=center", data)
            self.assertIn("argv=--anchor center", data)

            res = subprocess.run(
                [launcher, "--anchor", "southwest"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(env["MOCK_LOG"], encoding="utf-8") as fh:
                data = fh.read()
            self.assertIn("anchor=southwest", data)
            self.assertIn("argv=--anchor southwest", data)

            res = subprocess.run(
                [launcher, "--anchor", "bogus"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0)
            self.assertIn("unknown anchor 'bogus'", res.stderr)
            with open(env["MOCK_LOG"], encoding="utf-8") as fh:
                data = fh.read()
            self.assertIn("anchor=center", data)

    def test_toggle_on_repress_closes_running_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher, env = self._make_mock_env(tmp)
            env_stay = dict(env, MOCK_STAY_ALIVE="1")

            proc = subprocess.Popen([launcher, "--anchor", "southwest"], env=env_stay)
            try:
                pidfile = os.path.join(
                    env["XDG_RUNTIME_DIR"], f"demiarch-app-launcher.{os.getuid()}.pid"
                )
                deadline = time.time() + 3.0
                while time.time() < deadline and not os.path.exists(pidfile):
                    time.sleep(0.05)
                self.assertTrue(os.path.exists(pidfile), "mock launcher did not write pidfile")

                # launcher.sh running should return 0
                running_res = subprocess.run([launcher, "running"], env=env, check=False)
                self.assertEqual(running_res.returncode, 0)

                # Second press toggles it closed and exits 0
                toggle_res = subprocess.run([launcher], env=env, check=False)
                self.assertEqual(toggle_res.returncode, 0)

                proc.wait(timeout=3.0)
                self.assertFalse(os.path.exists(pidfile))
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_profiles_link_app_launcher(self):
        for profile in ("floating", "tiling"):
            conf = os.path.join(REPO_ROOT, "core", "desktops", profile, "profile.conf")
            with open(conf, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn(
                "shared/hypr/app-launcher.py:hypr/app-launcher.py",
                text,
                f"{profile}/profile.conf missing app-launcher.py link",
            )


class TestHeadlessXvfbRender(unittest.TestCase):
    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_renders_center_and_southwest_with_zero_gtk_criticals(self):
        script = (
            "import importlib.util, os, sys\n"
            "spec = importlib.util.spec_from_file_location('al', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "sys.modules['al'] = m\n"
            "spec.loader.exec_module(m)\n"
            "import gi; gi.require_version('Gtk', '3.0')\n"
            "from gi.repository import GLib, Gtk\n"
            "apps = [\n"
            "    m.DesktopApp('a.desktop', 'Ghostty', 'ghostty', generic_name='Terminal'),\n"
            "    m.DesktopApp('b.desktop', 'Firefox', 'firefox', generic_name='Web Browser'),\n"
            "]\n"
            "for anchor in ('center', 'southwest'):\n"
            "    win = m.create_launcher_window(anchor=anchor, apps=apps)\n"
            "    win.show_all()\n"
            "    win.entry.set_text('term')\n"
            "    assert len(win.filtered_apps) == 1 and win.filtered_apps[0].name == 'Ghostty'\n"
            "    GLib.timeout_add(80, lambda w=win: (w.dismiss(), False)[1])\n"
            "    Gtk.main()\n"
            "print('RENDER_OK')\n"
        )
        env = dict(os.environ)
        env.pop("DEMIARCH_NO_GTK", None)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", sys.executable, "-c", script, APP_LAUNCHER_PATH],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stderr: {res.stderr}")
        self.assertIn("RENDER_OK", res.stdout)
        self.assertNotIn("Gtk-CRITICAL", res.stderr)
        self.assertNotIn("Gdk-CRITICAL", res.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
