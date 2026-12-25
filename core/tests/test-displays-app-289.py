#!/usr/bin/env python3
"""Automated tests for the native Displays settings app and CLI (demiArch #289)."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
REPO_CORE = os.path.dirname(TESTS_DIR)
HYPR_DIR = os.path.join(REPO_CORE, "desktops", "shared", "hypr")
sys.path.insert(0, HYPR_DIR)

import displays  # noqa: E402


MOCK_MONITORS = [
    {
        "name": "DP-1",
        "description": "Dell Inc. U2723QE ABC123",
        "make": "Dell Inc.",
        "model": "U2723QE",
        "serial": "ABC123",
        "width": 3840,
        "height": 2160,
        "refreshRate": 60.0,
        "x": 0,
        "y": 0,
        "scale": 1.0,
        "transform": 0,
        "disabled": False,
        "focused": True,
        "vrr": False,
        "currentFormat": "XRGB8888",
        "supportsHdr": True,
        "colorManagementPreset": "auto",
        "mirrorOf": "none",
        "availableModes": [
            "3840x2160@120.00Hz",
            "3840x2160@60.00Hz",
            "2560x1440@144.00Hz",
            "1920x1080@60.00Hz",
            "1920x1080i@60.00Hz",
        ],
    },
    {
        "name": "HDMI-A-1",
        "description": "LG Electronics 27GL850 XYZ789",
        "make": "LG Electronics",
        "model": "27GL850",
        "serial": "XYZ789",
        "width": 2560,
        "height": 1440,
        "refreshRate": 144.0,
        "x": 3840,
        "y": 0,
        "scale": 1.0,
        "transform": 0,
        "disabled": False,
        "focused": False,
        "vrr": True,
        "currentFormat": "XRGB2101010",
        "supportsHdr": False,
        "colorManagementPreset": "srgb",
        "mirrorOf": "none",
        "availableModes": [
            "2560x1440@144.00Hz",
            "2560x1440@60.00Hz",
            "1920x1080@60.00Hz",
        ],
    },
    {
        "name": "eDP-1",
        "description": "Built-in Panel",
        "make": "BOE",
        "model": "NV140",
        "serial": "LAP01",
        "width": 1920,
        "height": 1200,
        "refreshRate": 60.0,
        "x": 0,
        "y": 2160,
        "scale": 1.25,
        "transform": 0,
        "disabled": True,
        "focused": False,
        "vrr": False,
        "currentFormat": "XRGB8888",
        "supportsHdr": False,
        "colorManagementPreset": "auto",
        "mirrorOf": "none",
        "availableModes": ["1920x1200@60.00Hz"],
    },
]


class TestArrangementMath(unittest.TestCase):
    def test_logical_size_scale_and_rotation(self):
        cfg = {"mode": "3840x2160@120.00", "scale": 1.5, "transform": 0}
        self.assertEqual(displays.logical_size(cfg), (2560, 1440))
        cfg_rot = {"mode": "3840x2160@120.00", "scale": 1.5, "transform": 1}
        self.assertEqual(displays.logical_size(cfg_rot), (1440, 2560))
        cfg_rot270 = {"mode": "2560x1440@60.00", "scale": 1.0, "transform": 3}
        self.assertEqual(displays.logical_size(cfg_rot270), (1440, 2560))

    def test_snap_adjacent_edges_and_guides(self):
        rects = {
            "DP-1": (0, 0, 2560, 1440),
            "HDMI-A-1": (2580, 12, 1920, 1080),
        }
        x, y, guides = displays.snap_position("HDMI-A-1", 2575, 10, rects, threshold=28)
        self.assertEqual((x, y), (2560, 0))
        axes = {(g["axis"], g["pos"], g["kind"]) for g in guides}
        self.assertIn(("x", 2560, "edge"), axes)
        self.assertIn(("y", 0, "edge"), axes)

    def test_snap_center_alignment(self):
        rects = {
            "DP-1": (0, 0, 2000, 1000),
            "HDMI-A-1": (2000, 210, 1000, 600),
        }
        # Center Y of DP-1 is 500; HDMI-A-1 height 600 -> top at 200 aligns centers
        x, y, guides = displays.snap_position("HDMI-A-1", 2005, 208, rects, threshold=28)
        self.assertEqual((x, y), (2000, 200))
        self.assertTrue(any(g["axis"] == "y" and g["kind"] == "center" and g["pos"] == 500 for g in guides))

    def test_detect_overlaps_and_normalize(self):
        rects = {"DP-1": (0, 0, 1920, 1080), "HDMI-A-1": (1900, 0, 1920, 1080)}
        self.assertEqual(displays.detect_overlaps(rects), [("DP-1", "HDMI-A-1")])
        rects_clean = {"DP-1": (0, 0, 1920, 1080), "HDMI-A-1": (1920, 0, 1920, 1080)}
        self.assertEqual(displays.detect_overlaps(rects_clean), [])

        cfgs = {
            "DP-1": {"name": "DP-1", "disabled": False, "mirror": None, "x": -100, "y": 50},
            "HDMI-A-1": {"name": "HDMI-A-1", "disabled": False, "mirror": None, "x": 1820, "y": 50},
        }
        displays.normalize_positions(cfgs)
        self.assertEqual((cfgs["DP-1"]["x"], cfgs["DP-1"]["y"]), (0, 0))
        self.assertEqual((cfgs["HDMI-A-1"]["x"], cfgs["HDMI-A-1"]["y"]), (1920, 0))


class TestLuaSerializationAndProfiles(unittest.TestCase):
    def test_lua_round_trip_and_luac_valid(self):
        cfgs = [
            {
                "name": "DP-1",
                "disabled": False,
                "mode": "3840x2160@120.00",
                "x": 0,
                "y": 0,
                "scale": 1.5,
                "transform": 0,
                "mirror": None,
                "vrr": 2,
                "bitdepth": 10,
                "cm": "hdr",
            },
            {
                "name": "HDMI-A-1",
                "disabled": False,
                "mode": "2560x1440@144.00",
                "x": 2560,
                "y": 0,
                "scale": 1,
                "transform": 1,
                "mirror": "DP-1",
                "vrr": 0,
                "bitdepth": 8,
                "cm": "auto",
            },
            {
                "name": "eDP-1",
                "disabled": True,
            },
        ]
        lua_text = displays.render_display_lua(cfgs, primary="DP-1")
        parsed = displays.parse_display_lua(lua_text)
        self.assertEqual(parsed["primary"], "DP-1")
        self.assertEqual(parsed["monitors"]["DP-1"]["vrr"], 2)
        self.assertEqual(parsed["monitors"]["DP-1"]["bitdepth"], 10)
        self.assertEqual(parsed["monitors"]["DP-1"]["cm"], "hdr")
        self.assertEqual(parsed["monitors"]["HDMI-A-1"]["mirror"], "DP-1")
        self.assertEqual(parsed["monitors"]["HDMI-A-1"]["transform"], 1)
        self.assertTrue(parsed["monitors"]["eDP-1"]["disabled"])

        if shutil.which("luac"):
            with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False) as tf:
                tf.write(lua_text)
                tf_path = tf.name
            try:
                res = subprocess.run(["luac", "-p", tf_path], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)
            finally:
                os.unlink(tf_path)

    def test_hardware_set_signature_order_independent(self):
        mons = [displays.monitor_to_config(m) for m in MOCK_MONITORS]
        sig1, tok1 = displays.hardware_set_signature(mons)
        sig2, tok2 = displays.hardware_set_signature(list(reversed(mons)))
        self.assertEqual(sig1, sig2)
        self.assertEqual(tok1, tok2)
        self.assertEqual(len(sig1), 12)


class TestCLIIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test-displays-289-")
        self.bin_dir = os.path.join(self.tmp, "bin")
        self.home_dir = os.path.join(self.tmp, "home")
        self.mock_dir = os.path.join(self.tmp, "mock")
        os.makedirs(self.bin_dir)
        os.makedirs(os.path.join(self.home_dir, ".config", "hypr"))
        os.makedirs(self.mock_dir)

        self.monitors_json = os.path.join(self.mock_dir, "monitors.json")
        self.hypr_log = os.path.join(self.mock_dir, "hyprctl.log")
        self.xrandr_log = os.path.join(self.mock_dir, "xrandr.log")
        self.xrdb_log = os.path.join(self.mock_dir, "xrdb.log")
        with open(self.monitors_json, "w", encoding="utf-8") as fh:
            json.dump(MOCK_MONITORS, fh)

        def write_mock(name, body):
            p = os.path.join(self.bin_dir, name)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("#!/usr/bin/env bash\n" + body)
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)

        write_mock("hyprctl", f"""
if [[ "$*" == "monitors all -j" || "$*" == "monitors -j" ]]; then
  cat "{self.monitors_json}"
  exit 0
fi
printf '%s\n' "$*" >> "{self.hypr_log}"
exit 0
""")
        write_mock("xrandr", f'printf "%s\n" "$*" >> "{self.xrandr_log}"\n')
        write_mock("xrdb", f'cat >> "{self.xrdb_log}"\n')
        write_mock("notify-send", "exit 0\n")

        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin_dir}:{self.env.get('PATH', '')}"
        self.env["HOME"] = self.home_dir
        self.env["XDG_CONFIG_HOME"] = os.path.join(self.home_dir, ".config")
        self.env["XDG_STATE_HOME"] = os.path.join(self.home_dir, ".local", "state")
        self.env["XDG_RUNTIME_DIR"] = os.path.join(self.tmp, "run")
        self.env["DISPLAY"] = ":99"
        self.env["DEMIARCH_DISPLAY_CONFIRM_SECONDS"] = "2"
        os.makedirs(self.env["XDG_RUNTIME_DIR"], exist_ok=True)
        self.display_sh = os.path.join(HYPR_DIR, "display.sh")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args, extra_env=None):
        env = self.env.copy()
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", self.display_sh, *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def read_log(self, path):
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [line.strip() for line in fh if line.strip()]

    def test_status_plain_and_json_and_last(self):
        r = self.run_cli("status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DP-1\ton\t3840x2160@60.00\t0x0\tscale=1\trot=0 [primary]", r.stdout)
        self.assertIn("HDMI-A-1\ton\t2560x1440@144.00\t3840x0\tscale=1\trot=0 [vrr:on 10bit cm:srgb]", r.stdout)
        self.assertIn("eDP-1\tdisabled", r.stdout)
        self.assertIn("last\tnone", r.stdout)

        rj = self.run_cli("status", "--json")
        self.assertEqual(rj.returncode, 0, rj.stderr)
        data = json.loads(rj.stdout)
        self.assertEqual(data["primary"], "DP-1")
        self.assertEqual(len(data["monitors"]), 3)
        self.assertTrue(data["monitors"][0]["supports_hdr"])
        self.assertEqual(len(data["hardware_set_id"]), 12)

        rl = self.run_cli("last")
        self.assertEqual(rl.stdout.strip(), "none")

    def test_list_resolutions_rates_skip_interlaced(self):
        r = self.run_cli("resolutions", "DP-1")
        self.assertEqual(r.stdout.strip().splitlines(), ["3840x2160", "2560x1440", "1920x1080"])
        rr = self.run_cli("rates", "DP-1", "3840x2160")
        self.assertEqual(rr.stdout.strip().splitlines(), ["120.00", "60.00"])
        rl = self.run_cli("list")
        self.assertIn("DP-1\t3840x2160@60.00\t1\tDell Inc.", rl.stdout)
        self.assertNotIn("eDP-1", rl.stdout)

    def test_dry_run_makes_zero_changes(self):
        r = self.run_cli(
            "set", "DP-1",
            "--mode", "3840x2160@120.00",
            "--scale", "1.5",
            "--vrr", "fullscreen",
            "--hdr", "on",
            "--dry-run",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dry-run:", r.stdout)
        self.assertIn('vrr = 2, bitdepth = 10, cm = "hdr"', r.stdout)
        self.assertEqual(self.read_log(self.hypr_log), [])
        self.assertFalse(os.path.exists(os.path.join(self.home_dir, ".config", "hypr", "display.lua")))

    def test_set_and_persist_and_last_action_and_xdpi(self):
        r = self.run_cli(
            "set", "DP-1",
            "--resolution", "3840x2160",
            "--rate", "120",
            "--scale", "1.5",
            "--transform", "2",
            "--vrr", "on",
            "--hdr", "on",
            "--primary",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        log = self.read_log(self.hypr_log)
        self.assertIn(
            'eval hl.monitor({ output = "DP-1", mode = "3840x2160@120.00", position = "0x0", scale = 1.5, transform = 2, vrr = 1, bitdepth = 10, cm = "hdr" })',
            log,
        )
        lua_path = os.path.join(self.home_dir, ".config", "hypr", "display.lua")
        self.assertTrue(os.path.isfile(lua_path))
        with open(lua_path, encoding="utf-8") as fh:
            lua = fh.read()
        self.assertIn("-- primary: DP-1", lua)
        self.assertIn('cm = "hdr"', lua)
        self.assertTrue(len(self.read_log(self.xrdb_log)) >= 1)
        self.assertIn("--output DP-1 --primary", self.read_log(self.xrandr_log))
        self.assertIn("set DP-1 mode=3840x2160@120.00", self.run_cli("last").stdout)

    def test_enable_disable_mirror_extend_arrange(self):
        self.assertEqual(self.run_cli("disable", "HDMI-A-1").returncode, 0)
        self.assertIn('eval hl.monitor({ output = "HDMI-A-1", disabled = true })', self.read_log(self.hypr_log))

        self.assertEqual(self.run_cli("enable", "eDP-1").returncode, 0)
        self.assertEqual(self.run_cli("mirror", "HDMI-A-1", "DP-1").returncode, 0)
        self.assertIn('mirror = "DP-1"', "\n".join(self.read_log(self.hypr_log)))

        self.assertEqual(self.run_cli("extend", "HDMI-A-1").returncode, 0)
        r = self.run_cli("arrange", "DP-1=-200x100", "HDMI-A-1=3640x100", "--normalize")
        self.assertEqual(r.returncode, 0, r.stderr)
        lua_path = os.path.join(self.home_dir, ".config", "hypr", "display.lua")
        with open(lua_path, encoding="utf-8") as fh:
            parsed = displays.parse_display_lua(fh.read())
        self.assertEqual((parsed["monitors"]["DP-1"]["x"], parsed["monitors"]["DP-1"]["y"]), (0, 0))
        self.assertEqual((parsed["monitors"]["HDMI-A-1"]["x"], parsed["monitors"]["HDMI-A-1"]["y"]), (3840, 0))

    def test_safe_apply_revert_and_reset(self):
        # Apply with auto-confirm=0 -> must apply then revert and leave no display.lua
        r = self.run_cli(
            "apply", "DP-1", "3840x2160@120.00", "1.5",
            extra_env={"DEMIARCH_DISPLAY_AUTO_CONFIRM": "0"},
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("reverted:", r.stdout)
        log = self.read_log(self.hypr_log)
        self.assertIn('eval hl.monitor({ output = "DP-1", mode = "3840x2160@120.00", position = "0x0", scale = 1.5, transform = 0 })', log)
        self.assertIn('eval hl.monitor({ output = "DP-1", mode = "3840x2160@60.00", position = "0x0", scale = 1, transform = 0 })', log)
        lua_path = os.path.join(self.home_dir, ".config", "hypr", "display.lua")
        self.assertFalse(os.path.exists(lua_path))

        # Apply with auto-confirm=1 -> persists display.lua
        r2 = self.run_cli(
            "apply", "DP-1", "3840x2160@120.00", "1.5",
            extra_env={"DEMIARCH_DISPLAY_AUTO_CONFIRM": "1"},
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertTrue(os.path.isfile(lua_path))

        # Reset with auto-confirm=0 -> reverts and restores display.lua
        r3 = self.run_cli("reset", extra_env={"DEMIARCH_DISPLAY_AUTO_CONFIRM": "0"})
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertTrue(os.path.isfile(lua_path))

        # Reset with --no-confirm -> removes display.lua
        r4 = self.run_cli("reset", "--no-confirm")
        self.assertEqual(r4.returncode, 0, r4.stderr)
        self.assertFalse(os.path.exists(lua_path))

    def test_profiles_and_hotplug(self):
        rs = self.run_cli("profiles", "save", "Desk Dual")
        self.assertEqual(rs.returncode, 0, rs.stderr)
        self.assertIn("saved profile: Desk Dual", rs.stdout)

        rl = self.run_cli("profiles", "list", "--json")
        profs = json.loads(rl.stdout)
        self.assertEqual(len(profs), 1)
        self.assertEqual(profs[0]["name"], "Desk Dual")
        self.assertTrue(profs[0]["active_hardware"])

        rm = self.run_cli("profiles", "match")
        self.assertIn("Desk Dual", rm.stdout)

        rh_dry = self.run_cli("hotplug", "apply", "--dry-run")
        self.assertIn("dry-run: hotplug apply Desk Dual", rh_dry.stdout)

        rh = self.run_cli("hotplug", "apply")
        self.assertEqual(rh.returncode, 0, rh.stderr)
        self.assertIn("applied: hotplug apply Desk Dual", rh.stdout)

        rd = self.run_cli("profiles", "delete", "Desk Dual")
        self.assertEqual(rd.returncode, 0, rd.stderr)
        self.assertEqual(self.run_cli("profiles", "list").stdout.strip(), "none")

    def test_identify_dry_run(self):
        r = self.run_cli("identify", "--seconds", "4", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertEqual(len(lines), 2)  # skips disabled eDP-1
        self.assertIn("identify\t1\tDP-1\t3840x2160@60.00\t0x0\t4s", lines[0])
        self.assertIn("identify\t2\tHDMI-A-1\t2560x1440@144.00\t3840x0\t4s", lines[1])


class TestWiringAndTheme(unittest.TestCase):
    def test_desktop_entry_and_profiles_wired(self):
        entry = os.path.join(REPO_CORE, "desktops", "shared", "settings-apps", "demiarch-display-settings.desktop")
        with open(entry, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("Name=Displays\n", text)
        self.assertIn("GenericName=Settings\n", text)
        self.assertIn("X-demiArch-Action=display.sh\n", text)
        for line in text.splitlines():
            if line.startswith(("Comment=", "Keywords=")):
                self.assertNotIn("demiarch", line.lower())

        for prof in ("floating", "tiling"):
            pconf = os.path.join(REPO_CORE, "desktops", prof, "profile.conf")
            with open(pconf, encoding="utf-8") as fh:
                ptxt = fh.read()
            self.assertIn("shared/hypr/display.sh:hypr/display.sh", ptxt)
            self.assertIn("shared/hypr/displays.py:hypr/displays.py", ptxt)

    def test_gtk3_matugen_css_parses_without_errors(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        pal = {
            "surface": "#131318",
            "container": "#1f1f25",
            "text": "#e4e1e9",
            "muted": "#918f9a",
            "primary": "#c1c1ff",
            "tertiary": "#e9b9d3",
            "urgent": "#ffb4ab",
        }
        css = displays.extra_displays_css(pal)
        errors = []
        provider = Gtk.CssProvider()
        provider.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
        provider.load_from_data(css.encode("utf-8"))
        self.assertEqual(errors, [], f"CSS parse errors: {errors}")

    def test_no_rofi_in_display_sh(self):
        with open(os.path.join(HYPR_DIR, "display.sh"), encoding="utf-8") as fh:
            lines = [l for l in fh if not l.lstrip().startswith("#")]
        self.assertFalse(any("rofi" in l for l in lines))


if __name__ == "__main__":
    unittest.main(verbosity=2)
