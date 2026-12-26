#!/usr/bin/env python3
"""Unit and headless Xvfb tests for the native GTK3 demiArch Updater."""

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.normpath(os.path.join(TESTS_DIR, ".."))
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
WAYBAR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "waybar")
UPDATER_PY = os.path.join(HYPR_DIR, "demiarch-updater.py")
UPDATER_SH = os.path.join(HYPR_DIR, "updater.sh")
UPDATES_SH = os.path.join(WAYBAR_DIR, "updates.sh")
COMMON_SH = os.path.join(CORE_DIR, "lib", "common.sh")


def _load_updater():
    spec = importlib.util.spec_from_file_location("demiarch_updater", UPDATER_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


UPD = _load_updater()


class IdentityAndSummaryTests(unittest.TestCase):
    def test_staging_drift_identity(self):
        ch, build = UPD.format_update_identity(
            channel="staging", installed_drift="155", available_drift="159"
        )
        self.assertEqual(ch, "Channel: staging")
        self.assertEqual(build, "Drift: #155 > #159")

    def test_staging_drift_up_to_date(self):
        ch, build = UPD.format_update_identity(
            channel="staging", installed_drift="#159", available_drift="#159"
        )
        self.assertEqual(ch, "Channel: staging")
        self.assertEqual(build, "Drift: #159 (up to date)")

    def test_stable_version_no_v_prefix(self):
        ch, build = UPD.format_update_identity(
            channel="main", installed_version="v0.1.23", available_version="v0.1.24"
        )
        self.assertEqual(ch, "Channel: stable")
        self.assertEqual(build, "Version: 0.1.23 > 0.1.24")
        self.assertNotIn("v0.", build)

    def test_stable_version_up_to_date(self):
        ch, build = UPD.format_update_identity(
            channel="main", installed_version="0.1.24", available_version="v0.1.24"
        )
        self.assertEqual(ch, "Channel: stable")
        self.assertEqual(build, "Version: 0.1.24 (up to date)")

    def test_pending_summary_counts(self):
        cache = {
            "checked": "1735000000",
            "release": "2",
            "release_state": "behind",
            "release_tag": "v0.1.24",
            "pacman": "14",
            "pacman_list": "linux, mesa, hyprland, …",
            "aur": "1",
            "aur_list": "yay-bin",
        }
        rows = {r["key"]: r for r in UPD.summarize_pending_updates(cache, channel="main")}
        self.assertEqual(rows["demiarch"]["value"], "2 releases behind")
        self.assertTrue(rows["demiarch"]["pending"])
        self.assertEqual(rows["system"]["value"], "14 packages")
        self.assertIn("linux", rows["system"]["detail"])
        self.assertEqual(rows["aur"]["value"], "1 package")
        self.assertEqual(rows["aur"]["detail"], "yay-bin")

    def test_pending_summary_pinned_snapshot(self):
        cache = {
            "checked": "1735000000",
            "release": "0",
            "release_state": "current",
            "release_tag": "v0.1.24",
            "snapshot": "2026-12-20",
            "mirrors": "snapshot",
            "pacman": "0",
            "aur": "0",
        }
        rows = {r["key"]: r for r in UPD.summarize_pending_updates(cache, channel="main")}
        self.assertEqual(rows["system"]["value"], "Pinned")
        self.assertIn("2026-12-20", rows["system"]["detail"])
        self.assertFalse(rows["system"]["pending"])

    def test_ansi_stripping_and_stage_detection(self):
        raw = "\x1b[1;34m:: Synchronizing package databases...\x1b[0m\r\n"
        cleaned = UPD.strip_ansi(raw)
        self.assertEqual(cleaned, ":: Synchronizing package databases...\n")
        self.assertEqual(UPD.detect_stage(cleaned), "Updating system packages…")
        self.assertEqual(UPD.detect_stage("Channel: staging"), "Checking channel & version…")
        self.assertEqual(UPD.detect_stage("Snapshot: snapper pre"), "Taking system snapshot…")
        self.assertEqual(UPD.detect_stage("Refreshing demiarch-bar"), "Refreshing desktop & bar…")

    def test_up_to_date_detection(self):
        self.assertTrue(UPD.detect_up_to_date("there is nothing to do\n", 0))
        self.assertFalse(UPD.detect_up_to_date("Upgrading linux\nthere is nothing to do\n", 0))
        self.assertFalse(UPD.detect_up_to_date("there is nothing to do\n", 1))

    def test_dry_run_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "state.conf")
            cache_dir = os.path.join(tmp, "cache", "demiarch")
            os.makedirs(cache_dir)
            with open(state, "w") as fh:
                fh.write('DEMIARCH_CHANNEL="main"\nDEMIARCH_VERSION="0.1.23"\n')
            with open(os.path.join(cache_dir, "updates.cache"), "w") as fh:
                fh.write("checked=1735000000\nrelease=1\nrelease_state=behind\nrelease_tag=v0.1.24\npacman=5\naur=0\n")
            env = dict(os.environ)
            env["DEMIARCH_STATE_FILE"] = state
            env["XDG_CACHE_HOME"] = os.path.join(tmp, "cache")
            res = subprocess.run(
                [sys.executable, UPDATER_PY, "--dry-run", "--json"],
                env=env, capture_output=True, text=True, check=True,
            )
            data = json.loads(res.stdout)
            self.assertEqual(data["channel_line"], "Channel: stable")
            self.assertEqual(data["build_line"], "Version: 0.1.23 > 0.1.24")
            self.assertEqual(len(data["rows"]), 3)


class PrivilegeAndWiringTests(unittest.TestCase):
    def test_askpass_wrapper_permissions_and_env(self):
        wrapper = UPD.create_askpass_wrapper(
            UPDATER_PY,
            env={
                "WAYLAND_DISPLAY": "wayland-1",
                "DISPLAY": ":0",
                "XDG_RUNTIME_DIR": "/run/user/1000",
                "HOME": "/home/test",
            },
        )
        try:
            mode = stat.S_IMODE(os.stat(wrapper).st_mode)
            self.assertEqual(mode, 0o700)
            with open(wrapper) as fh:
                body = fh.read()
            self.assertIn("WAYLAND_DISPLAY=wayland-1", body)
            self.assertIn("--askpass", body)
        finally:
            UPD.cleanup_askpass_wrapper(wrapper)
            self.assertFalse(os.path.exists(wrapper))

    def test_sudo_run_tool_uses_askpass_when_non_tty(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_bin = os.path.join(tmp, "bin")
            root_dir = os.path.join(tmp, "root")
            os.makedirs(mock_bin)
            os.makedirs(os.path.join(root_dir, "bin"))
            log_file = os.path.join(tmp, "sudo.log")
            mock_sudo = os.path.join(mock_bin, "sudo")
            with open(mock_sudo, "w") as fh:
                fh.write(
                    "#!/usr/bin/env bash\n"
                    'printf "%s\n" "$*" >> "$MOCK_SUDO_LOG"\n'
                    "exit 0\n"
                )
            os.chmod(mock_sudo, 0o755)
            mock_askpass = os.path.join(mock_bin, "askpass")
            with open(mock_askpass, "w") as fh:
                fh.write("#!/usr/bin/env bash\necho secret\n")
            os.chmod(mock_askpass, 0o755)

            env = dict(os.environ)
            env["PATH"] = f"{mock_bin}:{env.get('PATH', '')}"
            env["MOCK_SUDO_LOG"] = log_file
            env["SUDO_ASKPASS"] = mock_askpass
            env["DEMIARCH_ROOT"] = root_dir

            cmd = f'source "{COMMON_SH}"; sudo_run_tool update --ref staging'
            res = subprocess.run(
                ["bash", "-c", cmd],
                stdin=subprocess.DEVNULL,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(log_file) as fh:
                lines = [l.strip() for l in fh if l.strip()]
            # Must use single sudo -A invocation (no double prompt, no TTY hang)
            self.assertEqual(len(lines), 1)
            self.assertTrue(lines[0].startswith("-A env DEMIARCH_SUDO_SESSION=1"))

    def test_updates_sh_gui_vs_terminal_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_bin = os.path.join(tmp, "bin")
            os.makedirs(mock_bin)
            gui_log = os.path.join(tmp, "gui.log")
            term_log = os.path.join(tmp, "term.log")

            mock_upd = os.path.join(mock_bin, "mock-updater")
            with open(mock_upd, "w") as fh:
                fh.write(f'#!/usr/bin/env bash\necho "GUI_LAUNCH" > "{gui_log}"\n')
            os.chmod(mock_upd, 0o755)

            mock_ghostty = os.path.join(mock_bin, "ghostty")
            with open(mock_ghostty, "w") as fh:
                fh.write(f'#!/usr/bin/env bash\necho "TERM_LAUNCH $*" > "{term_log}"\n')
            os.chmod(mock_ghostty, 0o755)

            # With WAYLAND_DISPLAY set -> launches native GTK updater
            env_gui = {
                "PATH": f"{mock_bin}:/usr/bin:/bin",
                "HOME": tmp,
                "WAYLAND_DISPLAY": "wayland-1",
                "DEMIARCH_UPDATER_BIN": mock_upd,
            }
            subprocess.run(["bash", UPDATES_SH, "update"], env=env_gui, check=True)
            self.assertTrue(os.path.exists(gui_log))
            self.assertFalse(os.path.exists(term_log))

            # Without DISPLAY/WAYLAND_DISPLAY -> falls back to Ghostty terminal
            os.unlink(gui_log)
            env_term = {
                "PATH": f"{mock_bin}:/usr/bin:/bin",
                "HOME": tmp,
                "DEMIARCH_UPDATER_BIN": mock_upd,
            }
            subprocess.run(["bash", UPDATES_SH, "update"], env=env_term, check=True)
            self.assertFalse(os.path.exists(gui_log))
            self.assertTrue(os.path.exists(term_log))

    def test_profiles_rules_and_settings_desktop(self):
        for prof in ("floating", "tiling"):
            p = os.path.join(CORE_DIR, "desktops", prof, "profile.conf")
            with open(p) as fh:
                txt = fh.read()
            self.assertIn("shared/hypr/demiarch-updater.py:hypr/demiarch-updater.py", txt)
            self.assertIn("shared/hypr/updater.sh:hypr/updater.sh", txt)

        rules = os.path.join(HYPR_DIR, "rules.lua")
        with open(rules) as fh:
            rtxt = fh.read()
        self.assertIn('name = "demiarch-updater"', rtxt)
        self.assertIn("demiarch-updater-askpass", rtxt)

        desktop = os.path.join(CORE_DIR, "desktops", "shared", "settings-apps", "demiarch-update.desktop")
        self.assertTrue(os.path.isfile(desktop))
        with open(desktop) as fh:
            dtxt = fh.read()
        self.assertIn("Name=Update", dtxt)
        self.assertIn("X-demiArch-Action=updater.sh", dtxt)



class UpdaterAnchorTests(unittest.TestCase):
    def test_normalize_anchor_and_fallback(self):
        for name in ("center", "southeast", "northeast", "southwest", "northwest", "north", "south", "east", "west"):
            self.assertEqual(UPD.normalize_anchor(name), name)
        self.assertEqual(UPD.normalize_anchor(None), "center")
        self.assertEqual(UPD.normalize_anchor(""), "center")
        self.assertEqual(UPD.normalize_anchor("bottom-right"), "southeast")
        self.assertEqual(UPD.normalize_anchor("top-right"), "northeast")
        self.assertEqual(UPD.normalize_anchor("invalid-corner"), "center")

    def test_flush_anchor_css_matches_demiarch_menu(self):
        css = UPD.UPDATER_CSS
        self.assertIn(".demiarch-updater-frame.southeast", css)
        self.assertIn("border-radius: 10px 0 0 0;", css)
        self.assertIn("border-width: 2px 0 0 2px;", css)
        self.assertIn(".demiarch-updater-frame.northeast", css)
        self.assertIn("border-radius: 0 0 0 10px;", css)
        self.assertIn("border-width: 0 0 2px 2px;", css)
        self.assertIn(".demiarch-updater-frame.southwest", css)
        self.assertIn(".demiarch-updater-frame.northwest", css)
        self.assertIn(".demiarch-updater-frame.center", css)

    def test_anchor_placement_edges_margins_and_workarea_clamping(self):
        geom = (0, 0, 1280, 720)
        se = UPD.compute_anchor_placement("southeast", 560, 400, bar_height=44, monitor_geom=geom)
        self.assertEqual(se["edges"], ["bottom", "right"])
        self.assertEqual(se["exclusive_zone"], 0)
        self.assertEqual(se["margins"], {"top": 0, "bottom": 0, "left": 0, "right": 0})
        self.assertEqual(se["bar_offset_margins"], {"top": 0, "bottom": 44, "left": 0, "right": 0})
        self.assertEqual(se["fallback_x"], 1280 - 560)
        self.assertEqual(se["fallback_y"], 720 - 44 - 400)
        self.assertLessEqual(se["clamped_height"], se["max_height"])
        self.assertGreaterEqual(se["fallback_y"], 0)

        ne = UPD.compute_anchor_placement("northeast", 560, 400, bar_height=44, monitor_geom=geom)
        self.assertEqual(ne["edges"], ["top", "right"])
        self.assertEqual(ne["bar_offset_margins"], {"top": 44, "bottom": 0, "left": 0, "right": 0})
        self.assertEqual(ne["fallback_x"], 1280 - 560)
        self.assertEqual(ne["fallback_y"], 44)

        # Oversized height clamps cleanly within monitor work area so it never clips off-screen
        tall = UPD.compute_anchor_placement("southeast", 560, 2000, bar_height=44, monitor_geom=geom)
        self.assertEqual(tall["clamped_height"], tall["max_height"])
        self.assertLessEqual(tall["fallback_y"] + tall["clamped_height"], 720 - 44)
        self.assertGreaterEqual(tall["fallback_y"], 0)
        self.assertGreaterEqual(tall["log_height"], 100)
        self.assertLessEqual(tall["log_height"], 220)

        ctr = UPD.compute_anchor_placement("center", 560, 360, bar_height=44, monitor_geom=geom)
        self.assertEqual(ctr["edges"], [])
        self.assertEqual(ctr["exclusive_zone"], -1)
        self.assertEqual(ctr["fallback_x"], (1280 - 560) // 2)
        self.assertEqual(ctr["fallback_y"], (720 - 360) // 2)

    def test_updates_sh_forwards_anchor_when_passed_and_omits_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = os.path.join(tmp, "fake-updater")
            out_file = os.path.join(tmp, "args.txt")
            with open(fake_bin, "w", encoding="utf-8") as fh:
                fh.write(f"#!/usr/bin/env bash\nprintf '%s\n' \"$@\" > {out_file}\n")
            os.chmod(fake_bin, 0o755)
            env = dict(os.environ)
            env["DISPLAY"] = ":99"
            env["DEMIARCH_UPDATER_BIN"] = fake_bin
            env.pop("DEMIARCH_UPDATER_TERMINAL", None)

            res = subprocess.run(
                ["bash", UPDATES_SH, "update", "--anchor", "southeast"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(out_file, encoding="utf-8") as fh:
                self.assertEqual(fh.read().splitlines(), ["--anchor", "southeast"])

            res2 = subprocess.run(
                ["bash", UPDATES_SH, "update"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            with open(out_file, encoding="utf-8") as fh:
                self.assertEqual(fh.read().splitlines(), [""])

            res3 = subprocess.run(
                ["bash", UPDATER_SH, "--anchor", "northeast"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(res3.returncode, 0, res3.stderr)
            with open(out_file, encoding="utf-8") as fh:
                self.assertEqual(fh.read().splitlines(), ["--anchor", "northeast"])

    def test_demiarch_bar_update_pill_anchor_helper_and_rules_blur(self):
        bar_py = os.path.join(HYPR_DIR, "demiarch-bar.py")
        spec = importlib.util.spec_from_file_location("demiarch_bar_anchor_check", bar_py)
        bar_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bar_mod)

        self.assertEqual(
            bar_mod.updates_click_cmd("bottom", cfg_home="/cfg"),
            ["/cfg/waybar/updates.sh", "update", "--anchor", "southeast"],
        )
        self.assertEqual(
            bar_mod.updates_click_cmd("top", cfg_home="/cfg"),
            ["/cfg/waybar/updates.sh", "update", "--anchor", "northeast"],
        )

        with open(bar_py, encoding="utf-8") as fh:
            bar_src = fh.read()
        self.assertIn('updates_click_cmd("bottom")', bar_src)

        rules_lua = os.path.join(HYPR_DIR, "rules.lua")
        with open(rules_lua, encoding="utf-8") as fh:
            rules_src = fh.read()
        self.assertIn('namespace = "^demiarch-updater$"', rules_src)

        with open(UPDATER_PY, encoding="utf-8") as fh:
            upd_src = fh.read()
        self.assertIn("KeyboardMode.ON_DEMAND", upd_src)


class HeadlessXvfbGtkTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not available")
    def test_gtk_states_streaming_and_zero_criticals(self):
        script = r"""
import importlib.util, os, sys, tempfile, time
spec = importlib.util.spec_from_file_location("demiarch_updater", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

Gdk, GLib, Gtk, _ = mod._import_gtk()

def pump(ms=150):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

# 0. Verify default update_cmd includes --yes and default logout_cmd uses hyprctl dispatch hl.dsp.exit()
w_def = mod.UpdaterWindow(preview_state="initial")
assert "--yes" in w_def.update_cmd, f"expected --yes in update_cmd, got {w_def.update_cmd}"
assert w_def.logout_cmd == ["hyprctl", "dispatch", "hl.dsp.exit()"], f"unexpected logout_cmd: {w_def.logout_cmd}"
w_def.win.destroy()
pump(30)

# 1. Verify all 4 preview states render cleanly
for st in ("initial", "running", "error", "complete"):
    w = mod.UpdaterWindow(preview_state=st)
    w.show()
    pump(100)
    if st == "error":
        assert w.log_expanded, "error state must auto-expand log"
        assert w.completion_actions.get_visible(), "error state must show Close/Log out/Reboot"
    elif st == "complete":
        assert w.completion_actions.get_visible(), "complete state must show Close/Log out/Reboot"
    w.win.destroy()
    pump(50)

# 2. Verify live streaming + error auto-expand + never auto-close + action button wiring
with tempfile.TemporaryDirectory() as tmp:
    logout_log = os.path.join(tmp, "logout.log")
    reboot_log = os.path.join(tmp, "reboot.log")
    w = mod.UpdaterWindow(
        update_cmd=["bash", "-c", "echo 'Channel: staging'; echo 'Synchronizing package databases...'; echo 'error: mirror failed'; exit 1"],
        refresh_cmd=["true"],
        logout_cmd=["bash", "-c", f"echo LOGOUT > {logout_log}"],
        reboot_cmd=["bash", "-c", f"echo REBOOT > {reboot_log}"],
    )
    w.show()
    pump(80)
    w.start_update()
    # Wait for background runner to finish and GLib.idle_add to deliver completion
    for _ in range(40):
        pump(50)
        if w.state == "error":
            break
    assert w.state == "error", f"expected error state, got {w.state}"
    assert w.log_expanded, "log must auto-expand on error"
    assert w.win.get_visible(), "window must never auto-close on failure"
    w.trigger_logout()
    w.trigger_reboot()
    assert os.path.exists(logout_log), "Log out button command did not run"
    assert os.path.exists(reboot_log), "Reboot button command did not run"
    w.win.destroy()
    pump(50)

# 3. Verify anchored southeast (initial + expanded log) and center geometry stay within monitor bounds
w_se = mod.UpdaterWindow(preview_state="initial", anchor="southeast")
w_se.show()
pump(100)
assert w_se.anchor == "southeast"
assert w_se.frame.get_style_context().has_class("southeast")
x0, y0 = w_se.win.get_position()
w0, h0 = w_se.win.get_size()
assert w0 <= 560, f"unexpected width {w0}"
assert y0 >= 0 and y0 + h0 <= 800 - 44 + 2, f"initial southeast clipped: y={y0}, h={h0}"
w_se.win.destroy()
pump(50)

w_se_err = mod.UpdaterWindow(preview_state="error", anchor="southeast")
w_se_err.show()
pump(100)
assert w_se_err.log_expanded, "error state must expand log"
x1, y1 = w_se_err.win.get_position()
w1, h1 = w_se_err.win.get_size()
assert w1 == w0, f"width jumped between states: {w0} vs {w1}"
assert y1 >= 0 and y1 + h1 <= 800 - 44 + 2, f"expanded southeast clipped: y={y1}, h={h1}"
w_se_err.win.destroy()
pump(50)

w_ctr = mod.UpdaterWindow(preview_state="initial", anchor="center")
w_ctr.show()
pump(100)
assert w_ctr.anchor == "center"
assert w_ctr.frame.get_style_context().has_class("center")
w_ctr.win.destroy()
pump(50)

print("XVFB_GTK_OK")
"""
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24", sys.executable, "-c", script, UPDATER_PY],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("XVFB_GTK_OK", res.stdout)
        self.assertNotIn("Gtk-CRITICAL", res.stderr)
        self.assertNotIn("Gdk-CRITICAL", res.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
