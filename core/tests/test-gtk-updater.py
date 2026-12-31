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
        self.assertEqual(ch, "Channel: main")
        self.assertEqual(build, "Version: 0.1.23 > 0.1.24")
        self.assertNotIn("v0.", build)

    def test_stable_version_up_to_date(self):
        ch, build = UPD.format_update_identity(
            channel="main", installed_version="0.1.24", available_version="v0.1.24"
        )
        self.assertEqual(ch, "Channel: main")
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

    def test_stale_behind_cache_reconciled_when_installed_matches_latest(self):
        cache = {
            "checked": "1735000000",
            "release": "1",
            "release_state": "behind",
            "release_tag": "v0.1.32",
            "pacman": "0",
            "aur": "0",
        }
        rows = {
            r["key"]: r
            for r in UPD.summarize_pending_updates(
                cache, channel="main", installed_version="0.1.32"
            )
        }
        self.assertEqual(rows["demiarch"]["value"], "Up to date")
        self.assertEqual(rows["demiarch"]["detail"], "Latest stable: 0.1.32")
        self.assertFalse(rows["demiarch"]["pending"])

    def test_read_installed_version_prefers_toolbox_over_stale_state(self):
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "VERSION"), "w", encoding="utf-8") as fh:
                fh.write("0.1.32" + chr(10))
            ver = UPD.read_installed_version(
                state={"DEMIARCH_VERSION": "0.1.31"}, toolbox_dir=td
            )
            self.assertEqual(ver, "0.1.32")

    def test_ansi_stripping_and_stage_detection(self):
        raw = "\x1b[1;34m:: Synchronizing package databases...\x1b[0m\r\n"
        cleaned = UPD.strip_ansi(raw)
        self.assertEqual(cleaned, ":: Synchronizing package databases...\n")
        self.assertEqual(UPD.detect_stage(cleaned), "Updating system packages…")
        self.assertEqual(UPD.detect_stage("Channel: staging"), "Checking channel & version…")
        self.assertEqual(UPD.detect_stage("Snapshot: snapper pre"), "Taking system snapshot…")
        self.assertEqual(UPD.detect_stage("Refreshing demiarch-bar"), "Refreshing desktop & bar…")

    def test_gpu_driver_stage_after_snapshot(self):
        snapshot = "Taking system snapshot…"
        packages = "Updating system packages…"
        gpu = "Installing GPU drivers…"
        desktop = "Refreshing desktop & bar…"
        sequences = [
            ("Preparing update…", [
                ("\n==> Snapshot", snapshot),
                ("✓ snapshot 12 taken; demiarch rollback can return to it", snapshot),
                ("==> System upgrade", packages),
                (":: Synchronizing package databases...", packages),
                (":: Retrieving packages...", packages),
                ("upgrading mesa...", gpu),
                ("upgrading linux...", packages),
                ("installing lib32-vulkan-radeon...", gpu),
                ("installing dkms...", packages),
                ("downgrading nvidia-utils...", gpu),
                (":: Running post-transaction hooks...", packages),
                ("(1/4) Remove upgraded DKMS modules", packages),
                ("(2/4) Install DKMS modules", packages),
                ("==> dkms install --no-depmod nvidia/580.105.08 -k 6.17.1-arch1-1", gpu),
                ("Cleaning build area... done.", gpu),
                ("Building module(s).......... done.", gpu),
                ("Signing module /var/lib/dkms/nvidia/580.105.08/nvidia.ko", gpu),
                ("Installing /lib/modules/6.17.1-arch1-1/updates/dkms/nvidia.ko.zst", gpu),
                ("==> dkms install --no-depmod nvidia/580.105.08 -k 6.12.1-lts", gpu),
                ("DKMS: install completed.", gpu),
                ("==> dkms install --no-depmod vboxhost/7.2.0 -k 6.12.1-lts", packages),
                ("Building module(s)... \x1b[0m", packages),
                ("(3/4) Updating linux initcpios...", packages),
                ("==> Rebuild", desktop),
                ("==> Restart or log out", "Finishing up…"),
                ("  - graphics driver nvidia-utils 570.1-1 -> 575.1-1", "Finishing up…"),
            ]),
        ]
        for start, sequence in sequences:
            stage = start
            for line, expected in sequence:
                stage = UPD.detect_stage(line, stage)
                self.assertEqual(stage, expected, line)

        for line in (
            "( 3/40) upgrading mesa [######################] 100%",
            "(4/40) installing nvidia-open-dkms",
            "(5/40) downgrading vulkan-intel",
            "\x1b[1;32mAutoinstall of module nvidia/580.105.08 for kernel 6.17.1-arch1-1 (x86_64)\x1b[0m",
        ):
            self.assertEqual(UPD.detect_stage(line, packages), gpu, line)

        for line in (
            "( 5/40) upgrading linux [######] 100%",
            "(5/40) installing dkms",
            "downgrading firefox...",
            "removing nvidia-open...",
            ":: Running post-transaction hooks...",
            "(3/4) Updating linux initcpios...",
            "(4/4) Update Desktop Database...",
            "==> depmod 6.17.1-arch1-1",
            "Autoinstall on 6.17.1-arch1-1 succeeded for module(s) nvidia.",
        ):
            self.assertEqual(UPD.detect_stage(line, gpu), packages, line)

        for start in (gpu, packages):
            self.assertEqual(UPD.detect_stage("==> Rebuild", start), desktop)
        self.assertEqual(UPD.detect_stage("✓ demiArch updated: 0.1.31 -> 0.1.32"), "Finishing up…")

    def test_mentions_of_gpu_drivers_do_not_start_gpu_stage(self):
        for start in ("Updating system packages…", "Refreshing desktop & bar…"):
            for line in (
                "Packages (3) mesa-26.1.0-1 nvidia-utils-580.105.08-1 dkms-3.2-1",
                " mesa-26.1.0-1-x86_64 downloading...",
                " nvidia-utils-580.105.08-1-x86_64",
                "warning: this NVIDIA card is older than the current driver supports.",
                "installed: linux-lts nvidia-open-dkms dkms",
                "would install: mesa nvidia-open",
                "(2/6) Install DKMS modules",
                "installing dkms...",
                "installing mesa-utils...",
                "removing nvidia-open...",
                "==> dkms install --no-depmod vboxhost/7.2.0 -k 6.17.1-arch1-1",
                "==> dkms remove --no-depmod nvidia/580.105.08 -k 6.17.1-arch1-1",
                "Autoinstall of module vboxhost/7.2.0 for kernel 6.17.1-arch1-1 (x86_64)",
                "Building module(s)...",
            ):
                self.assertNotEqual(UPD.detect_stage(line, start), "Installing GPU drivers…", (line, start))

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
            self.assertEqual(data["channel_line"], "Channel: main")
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
                    'if [[ $1 == -n ]]; then echo sudo: a password is required >&2; exit 1; fi\n'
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
            self.assertEqual(len(lines), 2)
            self.assertTrue(lines[0].startswith("-n env "))
            self.assertTrue(lines[1].startswith("-A env DEMIARCH_SUDO_SESSION=1"))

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
        # Matches CornerPanelWindow (demiarch_gtk.py) and calendar-panel.py 1:1
        self.assertEqual(se["exclusive_zone"], -1)
        self.assertEqual(se["margins"], {"top": 0, "bottom": 0, "left": 0, "right": 0})
        self.assertEqual(se["fallback_x"], 1280 - 560)
        self.assertEqual(se["fallback_y"], 720 - 400)
        self.assertLessEqual(se["clamped_height"], se["max_height"])
        self.assertGreaterEqual(se["fallback_y"], 0)

        ne = UPD.compute_anchor_placement("northeast", 560, 400, bar_height=44, monitor_geom=geom)
        self.assertEqual(ne["edges"], ["top", "right"])
        self.assertEqual(ne["exclusive_zone"], -1)
        self.assertEqual(ne["margins"], {"top": 0, "bottom": 0, "left": 0, "right": 0})
        self.assertEqual(ne["fallback_x"], 1280 - 560)
        self.assertEqual(ne["fallback_y"], 0)

        # Oversized height clamps cleanly within monitor_height - bar_height so opposite bar stays clear
        tall = UPD.compute_anchor_placement("southeast", 560, 2000, bar_height=44, monitor_geom=geom)
        self.assertEqual(tall["clamped_height"], tall["max_height"])
        self.assertLessEqual(tall["max_height"], 720 - 44)
        self.assertLessEqual(tall["fallback_y"] + tall["clamped_height"], 720)
        self.assertGreaterEqual(tall["fallback_y"], 44)
        self.assertGreaterEqual(tall["log_height"], 100)
        self.assertLessEqual(tall["log_height"], 220)

        ctr = UPD.compute_anchor_placement("center", 560, 360, bar_height=44, monitor_geom=geom)
        self.assertEqual(ctr["edges"], [])
        self.assertEqual(ctr["exclusive_zone"], -1)
        self.assertEqual(ctr["fallback_x"], (1280 - 560) // 2)
        self.assertEqual(ctr["fallback_y"], (720 - 360) // 2)

    def test_parse_post_update_advice_matches_core_tools_update_banners(self):
        # Neither needed (exact core/tools/update output)
        none_out = "==> Restart or log out\nok: no restart or log out needed\n"
        self.assertEqual(
            UPD.parse_post_update_advice(none_out),
            {"needs_reboot": False, "needs_logout": False},
        )

        # Reboot required (boxed banner with ANSI codes, exact core/tools/update output)
        reboot_out = (
            "\x1b[31m\x1b[1m############################################################\x1b[0m\n"
            "\x1b[31m\x1b[1m#  RESTART REQUIRED                                        #\x1b[0m\n"
            "\x1b[31m\x1b[1m#  A reboot is needed so the system does not keep running  #\x1b[0m\n"
            "\x1b[31m\x1b[1m#    - kernel linux 6.12.1 -> 6.12.2                       #\x1b[0m\n"
            "\x1b[31m\x1b[1m############################################################\x1b[0m\n"
        )
        self.assertEqual(
            UPD.parse_post_update_advice(reboot_out),
            {"needs_reboot": True, "needs_logout": False},
        )

        # Log out required (boxed banner with ANSI codes, exact core/tools/update output)
        logout_out = (
            "\x1b[33m\x1b[1m############################################################\x1b[0m\n"
            "\x1b[33m\x1b[1m#  LOG OUT AND BACK IN REQUIRED                            #\x1b[0m\n"
            "\x1b[33m\x1b[1m#    - Hyprland was updated; this session still runs old   #\x1b[0m\n"
            "\x1b[33m\x1b[1m############################################################\x1b[0m\n"
        )
        self.assertEqual(
            UPD.parse_post_update_advice(logout_out),
            {"needs_reboot": False, "needs_logout": True},
        )

        # Both banners present
        self.assertEqual(
            UPD.parse_post_update_advice(reboot_out + logout_out),
            {"needs_reboot": True, "needs_logout": True},
        )

        # Unrelated mentions in package logs must not trigger buttons
        noisy = "Upgrading foo (restart helper) and bar (logout-manager)...\nDone.\n"
        self.assertEqual(
            UPD.parse_post_update_advice(noisy),
            {"needs_reboot": False, "needs_logout": False},
        )

    def test_corner_panel_backdrop_blur_and_css_parity(self):
        self.assertEqual(UPD.BACKDROP_NAMESPACE, "demiarch-bar-panel-backdrop")
        self.assertEqual(UPD.UPDATER_NAMESPACE, "demiarch-updater")

        rules_lua = os.path.join(HYPR_DIR, "rules.lua")
        with open(rules_lua, encoding="utf-8") as fh:
            rules_src = fh.read()
        self.assertIn('namespace = "^demiarch-bar-panel-backdrop$"', rules_src)
        self.assertIn('dim_around = true, blur = true', rules_src)
        self.assertIn('name = "bar-corner-panel"', rules_src)
        self.assertIn('name = "bar-panel-layer-blur"', rules_src)

        # CSS card styling matches demiarch_menu.py and app-launcher.py (translucent for blur)
        self.assertIn("background-color: alpha({surface}, 0.88);", UPD.UPDATER_CSS)
        self.assertIn("border-color: alpha({primary}, 0.55);", UPD.UPDATER_CSS)
        self.assertIn("border-width: 2px;", UPD.UPDATER_CSS)
        self.assertIn("border-radius: 10px;", UPD.UPDATER_CSS)

        with open(UPDATER_PY, encoding="utf-8") as fh:
            upd_src = fh.read()
        self.assertIn("ls.set_namespace(window, BACKDROP_NAMESPACE)", upd_src)
        self.assertIn("ls.set_layer(window, ls.Layer.TOP)", upd_src)
        self.assertIn("ls.set_exclusive_zone(window, -1)", upd_src)
        self.assertIn("ls.set_keyboard_mode(window, ls.KeyboardMode.NONE)", upd_src)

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
        self.assertIn('namespace = "^demiarch-(tray-menu|menu|app-launcher|updater)$"', rules_src)
        self.assertIn('name = "bar-corner-panel"', rules_src)

        with open(UPDATER_PY, encoding="utf-8") as fh:
            upd_src = fh.read()
        # A normal floating window does not grab the keyboard exclusively, so the
        # separate --askpass password dialog can still take focus.
        self.assertIn("dg.FloatingPopupPlacer(", upd_src)
        self.assertNotIn("KeyboardMode.EXCLUSIVE", upd_src)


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

# 3. Verify conditional Log out / Reboot button visibility across all 6 combinations
def check_buttons(log_lines, exit_code, exp_logout, exp_reboot, exp_state):
    wc = mod.UpdaterWindow(preview_state="initial", anchor="southeast")
    wc.show()
    pump(40)
    wc._enter_running_view()
    wc.append_log(log_lines)
    wc.enter_completion_view(exit_code)
    # Even calling show_all() must never reveal hidden buttons (set_no_show_all)
    wc.completion_actions.show_all()
    pump(40)
    assert wc.state == exp_state, f"expected state {exp_state}, got {wc.state}"
    assert wc.close_btn.get_visible(), "Close button must always be visible"
    assert wc.logout_btn.get_visible() == exp_logout, f"logout_btn visible={wc.logout_btn.get_visible()}, expected {exp_logout}"
    assert wc.reboot_btn.get_visible() == exp_reboot, f"reboot_btn visible={wc.reboot_btn.get_visible()}, expected {exp_reboot}"
    wc.win.destroy()
    pump(30)

check_buttons("Upgrading foo...\nok: no restart or log out needed\n", 0, False, False, "complete")
check_buttons("Upgrading hyprland...\n#  LOG OUT AND BACK IN REQUIRED  #\n", 0, True, False, "complete")
check_buttons("Upgrading linux...\n#  RESTART REQUIRED  #\n", 0, False, True, "complete")
check_buttons("#  RESTART REQUIRED  #\n#  LOG OUT AND BACK IN REQUIRED  #\n", 0, True, True, "complete")
check_buttons("there is nothing to do\nAlready up to date.\n", 0, False, False, "up-to-date")
check_buttons("error: failed retrieving file\n", 1, False, False, "error")

# 4. Verify click-outside-to-close backdrop lifecycle & running/askpass safety
class FakeBackdrop:
    def __init__(self, on_click):
        self.on_click = on_click
        self.shown = False
        self.destroyed = False
        self.show_calls = 0
        self.hide_calls = 0
    def show(self):
        self.shown = True
        self.show_calls += 1
    def hide(self):
        self.shown = False
        self.hide_calls += 1
    def destroy(self):
        self.shown = False
        self.destroyed = True

# 4a. Clicking outside in initial state closes the anchored updater
wb = mod.UpdaterWindow(preview_state="initial", anchor="southeast")
wb._using_layer_shell = True
wb._placed = True
fake_bd = FakeBackdrop(wb._on_outside_click)
wb._create_backdrop = lambda: fake_bd
wb.show()
pump(40)
assert wb._backdrop is fake_bd and fake_bd.shown, "backdrop must be shown in initial state"
fake_bd.on_click()
assert wb._closed, "outside click in initial state must close updater"
assert fake_bd.destroyed, "closing updater must destroy backdrop"
wb.win.destroy()
pump(30)

# 4b. Running state hides backdrop & ignores outside clicks / focus-out; completion re-enables backdrop
wb2 = mod.UpdaterWindow(preview_state="initial", anchor="southeast")
wb2._using_layer_shell = True
wb2._placed = True
fake_bd2 = FakeBackdrop(wb2._on_outside_click)
wb2._create_backdrop = lambda: fake_bd2
wb2.show()
pump(40)
assert fake_bd2.shown
wb2._enter_running_view()
assert wb2.hold_open, "running state must set hold_open=True"
assert not fake_bd2.shown, "running state must hide backdrop so clicks/askpass are not blocked"
fake_bd2.on_click()
wb2._on_focus_out()
wb2._close_if_still_unfocused()
assert not wb2._closed, "outside click / focus-out during running must NOT close updater"

# Transition to complete re-enables backdrop and click-outside dismissal
wb2.append_log("Upgrading foo...\nok: no restart or log out needed\n")
wb2.enter_completion_view(0)
assert not wb2.hold_open, "completion must clear hold_open"
assert fake_bd2.shown, "completion must re-show backdrop"

# While hold_open is True (e.g. askpass active), outside click / focus-out must be ignored
wb2.set_hold_open(True)
assert not fake_bd2.shown
fake_bd2.on_click()
wb2._close_if_still_unfocused()
assert not wb2._closed, "hold_open must block outside click and focus-out close"

# Clearing hold_open re-enables click-outside dismissal
wb2.set_hold_open(False)
assert fake_bd2.shown
fake_bd2.on_click()
assert wb2._closed, "outside click in complete state must close updater"
assert fake_bd2.destroyed
wb2.win.destroy()
pump(30)

# 5. Verify anchored southeast (initial + expanded log) sits flush in bottom-right corner and never clips
w_se = mod.UpdaterWindow(preview_state="initial", anchor="southeast")
w_se.show()
pump(100)
assert w_se.anchor == "southeast"
assert w_se.frame.get_style_context().has_class("southeast")
x0, y0 = w_se.win.get_position()
w0, h0 = w_se.win.get_size()
assert w0 <= 560, f"unexpected width {w0}"
assert y0 >= 0 and y0 + h0 <= 800 + 2, f"initial southeast clipped: y={y0}, h={h0}"
assert abs((y0 + h0) - 800) <= 2, f"expected flush bottom corner (800), got y={y0}, h={h0}"
w_se.win.destroy()
pump(50)

w_se_err = mod.UpdaterWindow(preview_state="error", anchor="southeast")
w_se_err.show()
pump(100)
assert w_se_err.log_expanded, "error state must expand log"
x1, y1 = w_se_err.win.get_position()
w1, h1 = w_se_err.win.get_size()
assert w1 == w0, f"width jumped between states: {w0} vs {w1}"
assert y1 >= 0 and y1 + h1 <= 800 + 2, f"expanded southeast clipped: y={y1}, h={h1}"
assert abs((y1 + h1) - 800) <= 2, f"expected flush bottom corner (800), got y={y1}, h={h1}"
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



class InlineAuthNoticesAndTransitionTests(unittest.TestCase):
    def test_askpass_ipc_submit_cancel_retry_permissions_and_cleanup(self):
        prompts = []
        responses = [
            (True, "wrong-first-pw"),
            (True, "s3cr3t-second-pw!"),
            (False, ""),
        ]

        def on_request(prompt, respond):
            prompts.append(prompt)
            ok, pw = responses.pop(0)
            respond(ok, pw)

        srv = UPD.AskpassIpcServer(on_request)
        wrapper = None
        try:
            dir_mode = stat.S_IMODE(os.stat(srv.tmp_dir).st_mode)
            sock_mode = stat.S_IMODE(os.stat(srv.socket_path).st_mode)
            self.assertEqual(dir_mode, 0o700)
            self.assertEqual(sock_mode, 0o600)

            wrapper = UPD.create_askpass_wrapper(
                UPDATER_PY,
                env={"HOME": "/home/test"},
                ipc_socket=srv.socket_path,
            )
            with open(wrapper, encoding="utf-8") as fh:
                wrapper_body = fh.read()
            self.assertIn("--askpass-ipc", wrapper_body)
            self.assertIn("DEMIARCH_ASKPASS_SOCKET=", wrapper_body)
            self.assertNotIn("s3cr3t-second-pw!", wrapper_body)

            # Attempt 1 (simulating initial sudo prompt)
            r1 = subprocess.run(
                [wrapper, "[sudo] password for user:"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r1.stdout, "wrong-first-pw\n")

            # Attempt 2 (simulating sudo retry)
            r2 = subprocess.run(
                [wrapper, "[sudo] password for user:"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(r2.stdout, "s3cr3t-second-pw!\n")

            # Attempt 3 (user cancels)
            r3 = subprocess.run(
                [wrapper, "[sudo] password for user:"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(r3.returncode, 0)
            self.assertEqual(r3.stdout, "")

            self.assertEqual(len(prompts), 3)
            self.assertEqual(prompts[0], "[sudo] password for user:")
            # Ensure no password file was written in IPC or wrapper temp dirs
            self.assertEqual(os.listdir(srv.tmp_dir), ["askpass.sock"])
        finally:
            tmp_dir = srv.tmp_dir
            sock_path = srv.socket_path
            srv.close()
            UPD.cleanup_askpass_wrapper(wrapper)
            self.assertFalse(os.path.exists(sock_path))
            self.assertFalse(os.path.exists(tmp_dir))

    def test_notify_shim_suppresses_and_captures_without_blocking(self):
        shim_dir, capture_path = UPD.create_notify_shim()
        try:
            self.assertEqual(stat.S_IMODE(os.stat(shim_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(capture_path).st_mode), 0o600)
            env = dict(os.environ)
            env["PATH"] = f"{shim_dir}:{env.get('PATH', '')}"
            env["DEMIARCH_NOTIFY_CAPTURE"] = capture_path

            # Simulate core/tools/update's --wait relog notification and critical reboot notification
            res1 = subprocess.run(
                [
                    "notify-send", "-a", "demiArch", "-u", "normal", "-t", "0",
                    "--wait", "-A", "logout=Log out", "-A", "later=Later", "--",
                    "Log out and back in required",
                    "Hyprland was updated; this session still runs the old Hyprland\nLog out when you are ready.",
                ],
                env=env, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(res1.returncode, 0)

            res2 = subprocess.run(
                [
                    "notify-send", "-a", "demiArch", "-u", "critical", "--",
                    "Custom update notice", "Plugin cache rebuilt cleanly.",
                ],
                env=env, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(res2.returncode, 0)

            captured = UPD.read_captured_notifications(capture_path)
            self.assertEqual(len(captured), 2)
            self.assertEqual(captured[0]["summary"], "Log out and back in required")
            self.assertEqual(captured[1]["summary"], "Custom update notice")
            self.assertEqual(captured[1]["urgency"], "critical")

            notices = UPD.parse_post_update_notices("", captured_notifications=captured)
            self.assertTrue(notices["needs_logout"])
            self.assertFalse(notices["needs_reboot"])
            self.assertIn(
                "Hyprland was updated; this session still runs the old Hyprland",
                notices["relog_reasons"],
            )
            self.assertEqual(len(notices["extra_notices"]), 1)
            self.assertEqual(notices["extra_notices"][0]["summary"], "Custom update notice")
        finally:
            UPD.cleanup_notify_shim(shim_dir)
            self.assertFalse(os.path.exists(shim_dir))

    def test_parse_post_update_notices_extracts_banner_reasons_and_deduplicates(self):
        log_out = (
            "\x1b[31m\x1b[1m############################################################\x1b[0m\n"
            "\x1b[31m\x1b[1m#  RESTART REQUIRED                                        #\x1b[0m\n"
            "\x1b[31m\x1b[1m#  A reboot is needed so the system does not keep running  #\x1b[0m\n"
            "\x1b[31m\x1b[1m#  mismatched versions:                                    #\x1b[0m\n"
            "\x1b[31m\x1b[1m#    - kernel linux 6.12.1 -> 6.12.2                       #\x1b[0m\n"
            "\x1b[31m\x1b[1m#    - graphics mesa 24.3.1 -> 24.3.2                      #\x1b[0m\n"
            "\x1b[31m\x1b[1m#  Restart when you are ready: Super+Escape, then Restart. #\x1b[0m\n"
            "\x1b[31m\x1b[1m############################################################\x1b[0m\n"
        )
        captured = [
            {
                "urgency": "critical",
                "summary": "Restart required",
                "body": "kernel linux 6.12.1 -> 6.12.2\nRestart when you are ready: Super+Escape, then Restart.",
            }
        ]
        notices = UPD.parse_post_update_notices(log_out, captured_notifications=captured)
        self.assertTrue(notices["needs_reboot"])
        self.assertFalse(notices["needs_logout"])
        self.assertEqual(
            notices["reboot_reasons"],
            ["kernel linux 6.12.1 -> 6.12.2", "graphics mesa 24.3.1 -> 24.3.2"],
        )
        self.assertEqual(notices["extra_notices"], [])

    def test_parse_applied_transition_stable_staging_commit_and_noop(self):
        # Stable release upgrade
        t_stable = UPD.parse_applied_transition(
            "Channel: stable\nVersion: 0.1.23 > 0.1.24\n✓ demiArch updated: 0.1.23 -> 0.1.24 (a1b2c3d from v0.1.24)\n",
            pre_status={"channel": "main", "installed_version": "0.1.23"},
            post_status={"installed_version": "0.1.24"},
            up_to_date=False,
            exit_code=0,
        )
        self.assertEqual(t_stable["label"], "Version: 0.1.23 -> 0.1.24")
        self.assertTrue(t_stable["changed"])

        # Staging numeric drift upgrade
        t_drift = UPD.parse_applied_transition(
            "Channel: staging\nDrift: #155 > #159\n",
            pre_status={"channel": "staging", "installed_drift": "155"},
            post_status={"installed_drift": "159"},
            up_to_date=False,
            exit_code=0,
        )
        self.assertEqual(t_drift["label"], "Drift: #155 -> #159")
        self.assertTrue(t_drift["changed"])

        # Staging commit-hash fallback when drift counts are absent
        t_commit = UPD.parse_applied_transition(
            "Channel: staging\n✓ demiArch updated: 0.1.24 -> 0.1.24 (a1b2c3d from staging)\n",
            pre_status={"channel": "staging", "installed_commit": "945114f012345678"},
            post_status={"installed_commit": "a1b2c3d987654321"},
            up_to_date=False,
            exit_code=0,
        )
        self.assertEqual(t_commit["label"], "Drift: #945114f -> #a1b2c3d")
        self.assertTrue(t_commit["changed"])

        # Already up to date
        t_noop = UPD.parse_applied_transition(
            "Channel: stable\nVersion: 0.1.24 > 0.1.24\nAlready up to date.\n",
            pre_status={"channel": "main", "installed_version": "0.1.24"},
            post_status={"installed_version": "0.1.24"},
            up_to_date=True,
            exit_code=0,
        )
        self.assertEqual(t_noop["label"], "Version: 0.1.24 (up to date)")
        self.assertFalse(t_noop["changed"])

        # System packages updated while demiArch version unchanged
        t_sys = UPD.parse_applied_transition(
            "Channel: stable\nVersion: 0.1.24 > 0.1.24\nUpgrading mesa...\n",
            pre_status={"channel": "main", "installed_version": "0.1.24"},
            post_status={"installed_version": "0.1.24"},
            up_to_date=False,
            exit_code=0,
        )
        self.assertEqual(t_sys["label"], "Version: 0.1.24 (system packages updated)")
        self.assertFalse(t_sys["changed"])

        # Failed update before completion
        t_fail = UPD.parse_applied_transition(
            "Channel: stable\nVersion: 0.1.23 > 0.1.24\nerror: failed\n",
            pre_status={"channel": "main", "installed_version": "0.1.23"},
            post_status={"installed_version": "0.1.23"},
            up_to_date=False,
            exit_code=1,
        )
        self.assertEqual(t_fail["label"], "Target version: 0.1.23 -> 0.1.24 (not completed)")
        self.assertFalse(t_fail["changed"])

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not available")
    def test_xvfb_inline_auth_retry_notify_suppression_and_transition(self):
        script = r"""
import importlib.util, os, stat, sys, tempfile, time
spec = importlib.util.spec_from_file_location("demiarch_updater", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk

def pump(ms=60):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

def wait_for(pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(30)
        if pred():
            return True
    return False

with tempfile.TemporaryDirectory() as tmp:
    # Fake update script that prompts SUDO_ASKPASS twice (retry), calls notify-send, and emits a relog banner
    fake_upd = os.path.join(tmp, "fake-update.sh")
    with open(fake_upd, "w") as fh:
        fh.write(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "echo 'Channel: stable'\n"
            "echo 'Version: 0.1.23 > 0.1.24'\n"
            "pw1=$(\"$SUDO_ASKPASS\" '[sudo] password for user:')\n"
            "if [[ $pw1 != 'good-pass-340' ]]; then\n"
            "  pw2=$(\"$SUDO_ASKPASS\" '[sudo] password for user:')\n"
            "  [[ $pw2 == 'good-pass-340' ]] || exit 1\n"
            "fi\n"
            "echo '✓ demiArch updated: 0.1.23 -> 0.1.24 (a1b2c3d from v0.1.24)'\n"
            "notify-send -a demiArch -u normal --wait -A logout='Log out' -- "
            "'Log out and back in required' 'Hyprland was updated; this session still runs the old Hyprland'\n"
            "notify-send -a demiArch -u normal -- 'Extra notice' 'Matugen theme refreshed.'\n"
            "echo '############################################################'\n"
            "echo '#  LOG OUT AND BACK IN REQUIRED                            #'\n"
            "echo '#    - Hyprland was updated; this session still runs old   #'\n"
            "echo '############################################################'\n"
            "exit 0\n"
        )
    os.chmod(fake_upd, 0o755)

    for anchor in ("southeast", "center"):
        w = mod.UpdaterWindow(update_cmd=[fake_upd], refresh_cmd=None, anchor=anchor)
        w.show()
        pump(60)
        w.start_update()

        # First askpass request appears inline inside the updater window
        assert wait_for(lambda: w.auth_active and w.auth_attempt == 1), f"first auth prompt did not appear ({anchor})"
        assert w.auth_box.get_visible(), "inline auth_box must be visible"
        assert w.hold_open, "hold_open must stay True during inline auth"
        # Focus-out and outside-click must NOT close while auth is active
        w._on_outside_click()
        w._on_focus_out()
        w._close_if_still_unfocused()
        assert not w._closed, f"window must not dismiss during inline auth ({anchor})"

        # Submit wrong password first -> triggers retry with error feedback
        w.auth_entry.set_text("wrong-pass")
        w._submit_inline_auth()
        assert wait_for(lambda: w.auth_active and w.auth_attempt == 2), f"retry prompt did not appear ({anchor})"
        assert w.auth_error_label.get_visible(), "retry must show inline error feedback"
        assert "Incorrect password" in w.auth_error_label.get_text()

        # Submit correct password -> completes update
        w.auth_entry.set_text("good-pass-340")
        w._submit_inline_auth()
        assert wait_for(lambda: w.state == "complete"), f"update did not complete ({anchor}), state={w.state}"

        # Password must never appear in logs
        full_log = "".join(w.full_log_chunks)
        assert "good-pass-340" not in full_log
        assert "wrong-pass" not in full_log

        # Version transition and in-window notice card must be visible
        assert w.transition_label.get_visible(), "transition_label must be visible"
        assert w.transition_label.get_text() == "Version: 0.1.23 -> 0.1.24", w.transition_label.get_text()
        assert w.notice_box.get_visible(), "notice_box must be visible"
        assert w.logout_btn.get_visible(), "logout_btn must be visible"
        assert not w.reboot_btn.get_visible(), "reboot_btn must stay hidden"
        assert w.askpass_server is None and w.notify_shim_dir is None, "IPC/shim must be cleaned up"

        w.win.destroy()
        pump(40)

    # Verify Escape cancels inline auth without closing the running window
    w_esc = mod.UpdaterWindow(preview_state="auth", anchor="southeast")
    cancelled = []
    w_esc._auth_respond = lambda ok, pw="": cancelled.append(ok)
    w_esc.show()
    pump(50)
    class FakeEv:
        keyval = Gdk.KEY_Escape
    handled = w_esc._on_key_press(w_esc.win, FakeEv())
    assert handled is True
    assert cancelled == [False]
    assert not w_esc.auth_active
    assert not w_esc._closed
    w_esc.win.destroy()
    pump(30)

print("XVFB_INLINE_AUTH_OK")
"""
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24", sys.executable, "-c", script, UPDATER_PY],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("XVFB_INLINE_AUTH_OK", res.stdout)
        self.assertNotIn("Gtk-CRITICAL", res.stderr)
        self.assertNotIn("Gdk-CRITICAL", res.stderr)

if __name__ == "__main__":
    unittest.main(verbosity=2)

