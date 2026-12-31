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
            'eval hl.monitor({ output = "DP-1", mode = "3840x2160@120.00", position = "0x0", scale = 1.5, transform = 2, vrr = 1, bitdepth = 10, cm = "hdr", sdr_eotf = "gamma22", sdrbrightness = 1.2, sdrsaturation = 1, sdr_min_luminance = 0.2, sdr_max_luminance = 80 })',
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


def _with_ids(monitors, **overrides_by_name):
    out = []
    for idx, m in enumerate(monitors):
        item = json.loads(json.dumps(m))
        item["id"] = idx
        item.update(overrides_by_name.get(item["name"], {}))
        out.append(item)
    return out


class _EnvMixin:
    """Isolated HOME/XDG dirs plus mock hyprctl that logs eval calls and can fail selected ones."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test-displays-289-review-")
        self.bin_dir = os.path.join(self.tmp, "bin")
        self.home_dir = os.path.join(self.tmp, "home")
        self.mock_dir = os.path.join(self.tmp, "mock")
        os.makedirs(self.bin_dir)
        os.makedirs(os.path.join(self.home_dir, ".config", "hypr"))
        os.makedirs(self.mock_dir)
        self.monitors_json = os.path.join(self.mock_dir, "monitors.json")
        self.hypr_log = os.path.join(self.mock_dir, "hyprctl.log")
        self.fail_pattern = os.path.join(self.mock_dir, "fail-pattern")
        self.lua_path = os.path.join(self.home_dir, ".config", "hypr", "display.lua")
        self.profiles_file = os.path.join(self.home_dir, ".config", "demiarch", "display-profiles.json")
        self.set_monitors(MOCK_MONITORS)

        def write_mock(name, body):
            pth = os.path.join(self.bin_dir, name)
            with open(pth, "w", encoding="utf-8") as fh:
                fh.write("#!/usr/bin/env bash\n" + body)
            os.chmod(pth, os.stat(pth).st_mode | stat.S_IXUSR)

        write_mock("hyprctl", f"""
if [[ "$*" == "monitors all -j" || "$*" == "monitors -j" ]]; then
  cat "{self.monitors_json}"
  exit 0
fi
printf '%s\n' "$*" >> "{self.hypr_log}"
if [[ -f "{self.fail_pattern}" ]] && [[ "$*" == *"$(cat "{self.fail_pattern}")"* ]]; then
  echo "mock failure" >&2
  exit 1
fi
exit 0
""")
        write_mock("xrandr", "exit 0\n")
        write_mock("xrdb", "cat > /dev/null\n")
        write_mock("notify-send", "exit 0\n")

        self.saved_env = dict(os.environ)
        os.environ["PATH"] = f"{self.bin_dir}:{self.saved_env.get('PATH', '')}"
        os.environ["HOME"] = self.home_dir
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.home_dir, ".config")
        os.environ["XDG_STATE_HOME"] = os.path.join(self.home_dir, ".local", "state")
        os.environ["XDG_RUNTIME_DIR"] = os.path.join(self.tmp, "run")
        os.environ["DISPLAY"] = os.environ.get("DISPLAY") or ":99"
        os.environ["DEMIARCH_DISPLAY_CONFIRM_SECONDS"] = "2"
        os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
        self.display_sh = os.path.join(HYPR_DIR, "display.sh")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_monitors(self, monitors):
        with open(self.monitors_json, "w", encoding="utf-8") as fh:
            json.dump(monitors, fh)

    def run_cli(self, *args):
        return subprocess.run(
            ["bash", self.display_sh, *args],
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=15,
        )

    def hypr_calls(self):
        if not os.path.exists(self.hypr_log):
            return []
        with open(self.hypr_log, encoding="utf-8") as fh:
            return [line.strip() for line in fh if line.strip()]

    def clear_hypr_log(self):
        if os.path.exists(self.hypr_log):
            os.unlink(self.hypr_log)

    def write_lua(self, text):
        with open(self.lua_path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def read_lua(self):
        if not os.path.exists(self.lua_path):
            return None
        with open(self.lua_path, encoding="utf-8") as fh:
            return fh.read()


class TestReviewMirrorAndVrr(_EnvMixin, unittest.TestCase):
    def test_numeric_mirror_of_id_resolves_to_name(self):
        # HDMI-A-1 (id 1) mirrors DP-1 (id 0); Hyprland reports mirrorOf as the numeric id.
        raw = _with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"mirrorOf": "0"}})
        cfgs = [displays.monitor_to_config(m, raw) for m in raw]
        by_name = {c["name"]: c for c in cfgs}
        self.assertEqual(by_name["HDMI-A-1"]["mirror"], "DP-1")
        self.assertIsNone(by_name["DP-1"]["mirror"])
        lua = displays.render_display_lua(cfgs)
        self.assertIn('mirror = "DP-1"', lua)
        self.assertNotIn('mirror = "0"', lua)

        # int id, numeric id of a later monitor, and an already-valid name
        raw_int = _with_ids(MOCK_MONITORS, **{"DP-1": {"mirrorOf": 1}})
        self.assertEqual(displays.monitor_to_config(raw_int[0], raw_int)["mirror"], "HDMI-A-1")
        raw_name = _with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"mirrorOf": "DP-1"}})
        self.assertEqual(displays.monitor_to_config(raw_name[1], raw_name)["mirror"], "DP-1")

        # unresolved numeric id, "none", and missing -> unset
        raw_bad = _with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"mirrorOf": "7"}, "DP-1": {"mirrorOf": 9}})
        self.assertIsNone(displays.monitor_to_config(raw_bad[1], raw_bad)["mirror"])
        self.assertIsNone(displays.monitor_to_config(raw_bad[0], raw_bad)["mirror"])
        self.assertIsNone(displays.resolve_mirror_target("none", raw))
        self.assertIsNone(displays.resolve_mirror_target(None, raw))
        self.assertIsNone(displays.resolve_mirror_target("", raw))

    def test_mirror_round_trip_through_load_lua_and_revert_snapshot(self):
        raw = _with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"mirrorOf": "0"}})
        self.set_monitors(raw)
        live = displays.load_monitors()
        hdmi = next(m for m in live if m["name"] == "HDMI-A-1")
        self.assertEqual(hdmi["mirror"], "DP-1")

        tx = displays.SafeApplyTransaction(live, live, action_summary="test")
        prev = {m["name"]: m for m in tx.previous_monitors}
        self.assertEqual(prev["HDMI-A-1"]["mirror"], "DP-1")
        tx.revert()
        calls = self.hypr_calls()
        self.assertTrue(any('output = "HDMI-A-1"' in c and 'mirror = "DP-1"' in c for c in calls), calls)
        self.assertFalse(any('mirror = "0"' in c for c in calls), calls)

        r = self.run_cli("status", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(next(m for m in data["monitors"] if m["name"] == "HDMI-A-1")["mirror"], "DP-1")

    def test_vrr_fullscreen_preserved_on_reload_and_revert_snapshot(self):
        # JSON reports vrr as active-state boolean (false here), config says fullscreen-only.
        self.write_lua(
            "-- primary: DP-1\n"
            'hl.monitor({ output = "DP-1", mode = "3840x2160@60.00", position = "0x0", scale = 1, transform = 0, vrr = 2 })\n'
        )
        live = {m["name"]: m for m in displays.load_monitors()}
        self.assertEqual(live["DP-1"]["vrr"], 2)
        # HDMI-A-1 has no configured vrr: falls back to the JSON boolean (true -> 1)
        self.assertEqual(live["HDMI-A-1"]["vrr"], 1)

        r = self.run_cli("status")
        self.assertIn("vrr:fullscreen", r.stdout)

        tx = displays.SafeApplyTransaction(list(live.values()), list(live.values()), action_summary="test")
        prev = {m["name"]: m for m in tx.previous_monitors}
        self.assertEqual(prev["DP-1"]["vrr"], 2)
        tx.revert()
        self.assertTrue(any('output = "DP-1"' in c and "vrr = 2" in c for c in self.hypr_calls()), self.hypr_calls())
        self.assertIn("vrr = 2", self.read_lua())

        # Changing an unrelated setting keeps vrr = 2 in the persisted file.
        r2 = self.run_cli("set", "DP-1", "--scale", "1.25")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("vrr = 2", self.read_lua())

    def test_vrr_from_matched_profile_when_not_in_display_lua(self):
        mons = [displays.monitor_to_config(m) for m in MOCK_MONITORS]
        sig_id, tokens = displays.hardware_set_signature(mons)
        os.makedirs(os.path.dirname(self.profiles_file), exist_ok=True)
        prof_mons = {m["name"]: displays.strip_runtime_fields(m) for m in mons}
        prof_mons["DP-1"]["vrr"] = 2
        with open(self.profiles_file, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "profiles": [
                {"id": sig_id, "name": "Desk", "hardware_set": tokens, "primary": "DP-1", "monitors": prof_mons}
            ]}, fh)
        live = {m["name"]: m for m in displays.load_monitors()}
        self.assertEqual(live["DP-1"]["vrr"], 2)

        # An older display.lua entry for the monitor without vrr does not override the profile.
        self.write_lua('hl.monitor({ output = "DP-1", mode = "3840x2160@60.00", position = "0x0", scale = 1, transform = 0 })\n')
        self.assertNotIn("vrr", displays.parse_display_lua(self.read_lua())["monitors"]["DP-1"])
        live = {m["name"]: m for m in displays.load_monitors()}
        self.assertEqual(live["DP-1"]["vrr"], 2)

        # display.lua wins over the profile when it explicitly configures vrr.
        self.write_lua('hl.monitor({ output = "DP-1", mode = "3840x2160@60.00", position = "0x0", scale = 1, transform = 0, vrr = 1 })\n')
        live = {m["name"]: m for m in displays.load_monitors()}
        self.assertEqual(live["DP-1"]["vrr"], 1)

        self.write_lua('hl.monitor({ output = "DP-1", mode = "3840x2160@60.00", position = "0x0", scale = 1, transform = 0, vrr = 0 })\n')
        live = {m["name"]: m for m in displays.load_monitors()}
        self.assertEqual(live["DP-1"]["vrr"], 0)

    def test_older_display_lua_without_vrr_preserves_live_vrr_on(self):
        # HDMI-A-1 reports adaptive sync active (vrr: true); an older entry without vrr keeps it on.
        self.write_lua('hl.monitor({ output = "HDMI-A-1", mode = "2560x1440@144.00", position = "3840x0", scale = 1, transform = 0 })\n')
        self.assertNotIn("vrr", displays.parse_display_lua(self.read_lua())["monitors"]["HDMI-A-1"])
        live = {m["name"]: m for m in displays.load_monitors()}
        self.assertEqual(live["HDMI-A-1"]["vrr"], 1)

        r = self.run_cli("status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("vrr:on", r.stdout)


class TestReviewLastActiveOutput(_EnvMixin, unittest.TestCase):
    def assert_refused(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("no enabled, non-mirrored display", result.stderr)
        self.assertEqual(self.hypr_calls(), [])
        self.assertIsNone(self.read_lua())

    def test_cli_disable_last_active_refused(self):
        self.assertEqual(self.run_cli("disable", "HDMI-A-1").returncode, 0)
        self.clear_hypr_log()
        os.unlink(self.lua_path)
        self.set_monitors(_with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"disabled": True}}))

        self.assert_refused(self.run_cli("disable", "DP-1"))
        self.assert_refused(self.run_cli("set", "DP-1", "--disable"))
        self.assert_refused(self.run_cli("set", "DP-1", "--disable", "--dry-run"))

        # Mirroring the last extended output onto the disabled one also leaves nothing extended.
        self.assert_refused(self.run_cli("mirror", "DP-1", "HDMI-A-1"))

    def test_cli_mirror_cycle_leaving_no_extended_output_refused(self):
        raw = _with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"mirrorOf": "0"}})
        self.set_monitors(raw)
        self.assert_refused(self.run_cli("mirror", "DP-1", "HDMI-A-1"))
        self.assert_refused(self.run_cli("set", "DP-1", "--mirror", "HDMI-A-1"))

    def test_cli_disable_allowed_when_other_extended_output_remains(self):
        r = self.run_cli("disable", "DP-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('output = "DP-1", disabled = true', "\n".join(self.hypr_calls()))

    def _save_profile_with(self, mutate):
        mons = [displays.monitor_to_config(m) for m in MOCK_MONITORS]
        sig_id, tokens = displays.hardware_set_signature(mons)
        prof_mons = {m["name"]: displays.strip_runtime_fields(m) for m in mons}
        mutate(prof_mons)
        os.makedirs(os.path.dirname(self.profiles_file), exist_ok=True)
        with open(self.profiles_file, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "profiles": [
                {"id": sig_id, "name": "Blank", "hardware_set": tokens, "primary": None, "monitors": prof_mons}
            ]}, fh)
        return sig_id

    def test_profile_and_hotplug_apply_refused(self):
        def disable_all(pm):
            for cfg in pm.values():
                cfg["disabled"] = True
        self._save_profile_with(disable_all)
        self.assert_refused(self.run_cli("profiles", "apply", "Blank"))
        self.assert_refused(self.run_cli("hotplug", "apply"))
        self.assert_refused(self.run_cli("hotplug", "apply", "--dry-run"))

        def mirror_all(pm):
            pm["DP-1"]["mirror"] = "HDMI-A-1"
            pm["HDMI-A-1"]["mirror"] = "DP-1"
            pm["eDP-1"]["disabled"] = True
        self._save_profile_with(mirror_all)
        self.assert_refused(self.run_cli("profiles", "apply", "Blank"))
        self.assert_refused(self.run_cli("hotplug", "apply"))

    def _gui_window(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        captured = {}
        orig_main = Gtk.main

        def fake_main():
            captured["app"] = sys._getframe(1).f_locals.get("app_win")

        Gtk.main = fake_main
        try:
            self.assertEqual(displays.run_gui(), 0)
        finally:
            Gtk.main = orig_main
        return captured["app"]

    def test_gui_disable_and_mirror_last_active_refused(self):
        self.set_monitors(_with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"disabled": True}}))
        app = self._gui_window()
        app.select_monitor("DP-1")
        self.assertTrue(app.enable_switch.get_active())
        app.enable_switch.set_active(False)
        self.assertTrue(app.enable_switch.get_active())
        self.assertFalse(app.draft["DP-1"]["disabled"])
        self.assertIn("at least one display", app.status_label.get_text())

        # Apply guard refuses a draft that has no enabled extended output.
        app.draft["DP-1"]["disabled"] = True
        app.on_apply(None)
        self.assertIsNone(app._tx)
        self.assertIn("Cannot apply", app.status_label.get_text())
        self.assertEqual(self.hypr_calls(), [])
        self.assertIsNone(self.read_lua())

    def test_gui_mirror_last_extended_refused(self):
        self.set_monitors(_with_ids(MOCK_MONITORS, **{"HDMI-A-1": {"mirrorOf": "0"}}))
        app = self._gui_window()
        app.select_monitor("DP-1")
        app.mirror_combo.set_active_id("HDMI-A-1")
        self.assertIsNone(app.draft["DP-1"]["mirror"])
        self.assertEqual(app.mirror_combo.get_active_id(), "none")
        self.assertIn("at least one display", app.status_label.get_text())

    def test_gui_signal_reverts_pending_safe_apply(self):
        import signal as sigmod
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        old_term = sigmod.getsignal(sigmod.SIGTERM)
        old_int = sigmod.getsignal(sigmod.SIGINT)
        try:
            app = self._gui_window()
            handler = sigmod.getsignal(sigmod.SIGTERM)
            app.draft["DP-1"]["scale"] = 1.5
            app.on_apply(None)
            self.assertIsNotNone(app._tx)
            self.clear_hypr_log()
            handler(sigmod.SIGTERM, None)
            self.assertIsNone(app._tx)
            calls = self.hypr_calls()
            self.assertTrue(any('output = "DP-1"' in c and "scale = 1," in c for c in calls), calls)
            self.assertIsNone(self.read_lua())
        finally:
            sigmod.signal(sigmod.SIGTERM, old_term)
            sigmod.signal(sigmod.SIGINT, old_int)


class TestReviewSafeApplyRollback(_EnvMixin, unittest.TestCase):
    def test_mid_apply_failure_rolls_back_earlier_monitors(self):
        live = displays.load_monitors()
        new = [dict(m) for m in live]
        for m in new:
            if m["name"] in ("DP-1", "HDMI-A-1"):
                m["scale"] = 1.5
        tx = displays.SafeApplyTransaction(live, new, action_summary="test")
        # Fail the eval for HDMI-A-1 (applied second alphabetically after DP-1).
        with open(self.fail_pattern, "w", encoding="utf-8") as fh:
            fh.write('output = "HDMI-A-1"')
        with self.assertRaises(RuntimeError):
            tx.apply()
        self.assertFalse(tx.applied)
        calls = self.hypr_calls()
        dp_calls = [c for c in calls if 'output = "DP-1"' in c]
        self.assertGreaterEqual(len(dp_calls), 2, calls)
        self.assertIn("scale = 1.5", dp_calls[0])
        self.assertIn("scale = 1,", dp_calls[-1])
        self.assertIsNone(self.read_lua())


class TestHdrSdrOptions(_EnvMixin, unittest.TestCase):
    CUSTOM = {
        "sdr_eotf": "srgb",
        "sdrbrightness": 1.5,
        "sdrsaturation": 0.8,
        "sdr_min_luminance": 0.0,
        "sdr_max_luminance": 120,
    }

    def hdr_live(self, cm="hdr"):
        monitors = json.loads(json.dumps(MOCK_MONITORS))
        monitors[0].update({
            "colorManagementPreset": cm,
            "currentFormat": "XRGB2101010",
            "sdrBrightness": 1.4,
            "sdrSaturation": 0.9,
            "sdrMinLuminance": 0.1,
            "sdrMaxLuminance": 100,
        })
        self.set_monitors(monitors)
        return monitors

    def test_writer_and_parser_round_trip_for_hdr_and_non_hdr(self):
        for cm in ("hdr", "hdredid"):
            for options in ({}, self.CUSTOM):
                with self.subTest(cm=cm, options=options):
                    cfg = {"name": "DP-1", "mode": "3840x2160@60.00", "scale": 1, "cm": cm, **options}
                    text = displays.format_monitor_lua(cfg)
                    parsed = displays.parse_display_lua(text)["monitors"]["DP-1"]
                    expected = options or displays.SDR_DEFAULTS
                    self.assertEqual({k: parsed[k] for k in displays.SDR_DEFAULTS}, expected)
                    self.assertEqual(displays.format_monitor_lua(parsed), text)
        for cm in ("auto", "srgb", "wide", "edid"):
            with self.subTest(cm=cm):
                cfg = {"name": "DP-1", "cm": cm, **self.CUSTOM}
                text = displays.format_monitor_lua(cfg)
                parsed = displays.parse_display_lua(text)["monitors"]["DP-1"]
                manual = 'hl.monitor({ output = "DP-1", cm = "%s", sdrbrightness = 1.5 })' % cm
                manual_parsed = displays.parse_display_lua(manual)["monitors"]["DP-1"]
                for key in displays.SDR_DEFAULTS:
                    self.assertNotIn(key, text)
                    self.assertNotIn(key, parsed)
                    self.assertNotIn(key, manual_parsed)
                    self.assertNotIn(key, displays.strip_runtime_fields(cfg))

    def test_live_hyprctl_values_and_saved_eotf(self):
        self.hdr_live("hdredid")
        mon = displays.load_monitors()[0]
        self.assertEqual(mon["sdrbrightness"], 1.4)
        self.assertEqual(mon["sdrsaturation"], 0.9)
        self.assertEqual(mon["sdr_min_luminance"], 0.1)
        self.assertEqual(mon["sdr_max_luminance"], 100)
        displays.write_display_lua([{**mon, "sdr_eotf": "srgb"}])
        mon = next(m for m in displays.load_monitors() if m["name"] == "DP-1")
        self.assertEqual(mon["sdr_eotf"], "srgb")
        status = json.loads(self.run_cli("status", "--json").stdout)
        self.assertEqual(status["monitors"][0]["sdrbrightness"], 1.4)
        self.assertEqual(status["monitors"][0]["sdr_eotf"], "srgb")

    def test_existing_hdr_without_options_gets_defaults_and_can_revert(self):
        monitors = self.hdr_live()
        monitors[0]["sdrBrightness"] = 1.0
        self.set_monitors(monitors)
        self.write_lua('hl.monitor({ output = "DP-1", cm = "hdr", bitdepth = 10 })\n')
        loaded = displays.load_monitors()
        mon = loaded[0]
        text = displays.format_monitor_lua(mon)
        self.assertIn('sdrbrightness = 1.2', text)
        self.assertIn('sdr_eotf = "gamma22"', text)
        self.assertIn('sdrsaturation = 0.9', text)
        tx = displays.SafeApplyTransaction([mon], [mon])
        tx.apply()
        tx.revert()
        calls = self.hypr_calls()
        restored = [c for c in calls if "hl.monitor(" in c][-1]
        self.assertIn("demiarch_hdr_decorations.set(true)", calls[-1])
        self.assertIn('sdrbrightness = 1,', restored)
        self.assertIn('sdr_eotf = "default"', restored)

        r = self.run_cli("set", "DP-1", "--sdr-brightness", "1.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        monitors[0] = {**monitors[0], "sdrBrightness": 1.0}
        self.set_monitors(monitors)
        self.assertIn("sdrbrightness = 1,", displays.format_monitor_lua(displays.load_monitors()[0]))

    def test_cli_sets_and_validates_sdr_options(self):
        r = self.run_cli(
            "set", "DP-1", "--hdr", "on",
            "--sdr-brightness", "0.5", "--sdr-saturation", "0", "--sdr-eotf", "gamma22force",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        saved = displays.parse_display_lua(self.read_lua())["monitors"]["DP-1"]
        self.assertEqual(saved["sdrbrightness"], 0.5)
        self.assertEqual(saved["sdrsaturation"], 0)
        self.assertEqual(saved["sdr_eotf"], "gamma22force")

        r = self.run_cli("set", "DP-1", "--cm", "hdredid", "--sdr-brightness", "3",
                         "--sdr-saturation", "2", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sdrbrightness = 3,", r.stdout)

        before = self.read_lua()
        self.clear_hypr_log()
        invalid = [
            ("--sdr-brightness", v) for v in ("0.49", "3.01", "nan", "inf", "abc")
        ] + [
            ("--sdr-saturation", v) for v in ("-0.1", "2.01", "nan", "inf")
        ] + [("--sdr-eotf", "pq")]
        for flag, value in invalid:
            with self.subTest(flag=flag, value=value):
                r = self.run_cli("set", "DP-1", "--hdr", "on", f"{flag}={value}")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("invalid", r.stderr)
        r = self.run_cli("set", "DP-1", "--sdr-brightness", "1.5")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("require HDR", r.stderr)
        self.assertEqual(self.read_lua(), before)
        self.assertEqual(self.hypr_calls(), [])

        self.hdr_live()
        r = self.run_cli("set", "DP-1", "--hdr", "off")
        self.assertEqual(r.returncode, 0, r.stderr)
        for key in displays.SDR_DEFAULTS:
            self.assertNotIn(key, displays.parse_display_lua(self.read_lua())["monitors"]["DP-1"])

    def test_profiles_and_persist_merge_keep_sdr_options(self):
        first = displays.monitor_to_config(MOCK_MONITORS[0])
        first.update({"cm": "hdr", "bitdepth": 10, **self.CUSTOM})
        second = displays.monitor_to_config(MOCK_MONITORS[1])
        second.update({"cm": "hdredid", **displays.SDR_DEFAULTS})
        displays.write_display_lua([first, second], primary="DP-1")
        displays.upsert_profile("HDR", [first, second], primary="DP-1")
        profile = displays.find_profile("HDR")
        self.assertEqual(displays.sdr_fields(profile["monitors"]["DP-1"]), self.CUSTOM)

        changed = {**second, "scale": 1.25}
        tx = displays.SafeApplyTransaction([first, second], [changed], new_primary="DP-1")
        tx.apply()
        tx.commit()
        saved = displays.parse_display_lua(self.read_lua())["monitors"]
        self.assertEqual(displays.sdr_fields(saved["DP-1"]), self.CUSTOM)
        self.assertEqual(displays.sdr_fields(saved["HDMI-A-1"]), displays.SDR_DEFAULTS)

        r = self.run_cli("profiles", "apply", "HDR")
        self.assertEqual(r.returncode, 0, r.stderr)
        saved = displays.parse_display_lua(self.read_lua())["monitors"]
        self.assertEqual(displays.sdr_fields(saved["DP-1"]), self.CUSTOM)

        tx = displays.SafeApplyTransaction([first, second], [first, second])
        tx.apply()
        tx.commit()
        self.assertEqual(
            displays.sdr_fields(displays.parse_display_lua(self.read_lua())["monitors"]["DP-1"]),
            self.CUSTOM,
        )


class TestHdrDecorations(_EnvMixin, unittest.TestCase):
    LUA = r"""
local proxy
proxy = setmetatable({}, { __index = function() return proxy end, __call = function() return proxy end })
local state = {}
local changes = 0
hl = setmetatable({
  config = function(c)
    if type(c) ~= "table" then return end
    if c.general and c.general.col then
      state.active = c.general.col.active_border or state.active
      state.inactive = c.general.col.inactive_border or state.inactive
      changes = changes + 1
    end
    if c.decoration and c.decoration.shadow then
      state.shadow = c.decoration.shadow.color or state.shadow
      state.inactive_shadow = c.decoration.shadow.color_inactive or state.inactive_shadow
    end
  end,
  on = function() end,
  get_config = function() return nil end,
}, { __index = function() return proxy end, __call = function() return proxy end })

local function encode(v)
  if type(v) ~= "table" then return tostring(v) end
  return table.concat(v.colors, " ") .. " " .. tostring(v.angle) .. "deg"
end
local function show(label)
  print(label .. "|" .. encode(state.active) .. "|" .. encode(state.inactive) .. "|" ..
        encode(state.shadow) .. "|" .. encode(state.inactive_shadow) .. "|" .. changes)
end

local dir = os.getenv("TEST_HYPR_DIR")
dofile(dir .. "/visuals.lua")
dofile(dir .. "/user-settings.lua")
show("load")
local before = demiarch_hdr_decorations
assert(load(os.getenv("TEST_ON")))()
show("on")
assert(load(os.getenv("TEST_OFF")))()
show("off")
"""

    def render_lua(self, saved=None, custom=False, matugen=True):
        if saved is not None:
            self.write_lua(saved)
        elif os.path.exists(self.lua_path):
            os.unlink(self.lua_path)
        colors = os.path.join(self.home_dir, ".config", "hypr", "matugen")
        os.makedirs(colors, exist_ok=True)
        if matugen:
            with open(os.path.join(colors, "hyprland.lua"), "w", encoding="utf-8") as f:
                f.write('m_primary="rgba(112233ff)"\nm_tertiary="rgba(445566ff)"\n'
                        'm_on_primary="rgba(778899ff)"\nm_on_tertiary="rgba(aabbccff)"\n')
        override_dir = os.path.join(self.home_dir, ".config", "demiarch")
        os.makedirs(override_dir, exist_ok=True)
        override = os.path.join(override_dir, "hyprland-settings.lua")
        if custom:
            with open(override, "w", encoding="utf-8") as f:
                f.write('hl.config({ general = { col = { active_border = '
                        '{ colors = { "rgba(010203ff)", "rgba(040506ff)" }, angle = 90 } } }, '
                        'decoration = { shadow = { color = '
                        '{ colors = { "rgba(000000aa)", "rgba(111111aa)" } }, '
                        'color_inactive = { colors = { "rgba(222222aa)", "rgba(333333aa)" } } } } })\n')
        elif os.path.exists(override):
            os.unlink(override)
        return self

    def run_decorations(self):
        commands = {}
        for name, enabled in (("on", True), ("off", False)):
            mons = [dict(MOCK_MONITORS[0], colorManagementPreset="hdr" if enabled else "srgb")]
            self.set_monitors(mons)
            self.clear_hypr_log()
            displays.apply_configs_live([displays.monitor_to_config(m, mons) for m in mons], primary=None)
            calls = [c[5:] for c in self.hypr_calls() if "demiarch_hdr_decorations" in c]
            self.assertEqual(len(calls), 1)
            commands[name] = calls[0]
        env = dict(os.environ, TEST_HYPR_DIR=HYPR_DIR, TEST_ON=commands["on"], TEST_OFF=commands["off"])
        r = subprocess.run(["lua", "-"], input=self.LUA, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        return {line.split("|")[0]: line.split("|")[1:] for line in r.stdout.splitlines()}

    @staticmethod
    def monitor_line(name, cm, disabled=False):
        if disabled:
            return f'hl.monitor({{ output = "{name}", disabled = true }})\n'
        return f'hl.monitor({{ output = "{name}", cm = "{cm}" }})\n'

    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_hdr_solid_colors_and_sdr_gradients(self):
        gradient = ["rgba(112233ff) rgba(445566ff) 45deg",
                    "rgba(778899ff) rgba(aabbccff) 45deg", "rgba(0a0a10cc)", "nil"]
        solid = ["rgba(112233ff)", "rgba(778899ff)", "rgba(0a0a10cc)", "nil"]
        sdr_cases = [
            None,
            self.monitor_line("DP-1", "srgb") + self.monitor_line("HDMI-A-1", "wide"),
            self.monitor_line("DP-1", "edid"),
            "-- " + self.monitor_line("DP-1", "hdr"),
        ]
        for saved in sdr_cases:
            with self.subTest(saved=saved):
                self.render_lua(saved)
                result = self.run_decorations()
                self.assertEqual(result["load"][:4], gradient)
                self.assertEqual(result["load"][4], "1")
                self.assertEqual(result["on"][:4], solid)
                self.assertEqual(result["off"][:4], gradient)

        for cm in ("hdr", "hdredid"):
            with self.subTest(cm=cm):
                self.render_lua(self.monitor_line("DP-1", "srgb") + self.monitor_line("HDMI-A-1", cm))
                result = self.run_decorations()
                self.assertEqual(result["load"][:4], solid)
                self.assertEqual(result["on"][:4], solid)
                self.assertEqual(result["off"][:4], gradient)

    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_hdr_uses_user_gradient_colors_and_restores_them(self):
        for initial in ("srgb", "hdr"):
            with self.subTest(initial=initial):
                self.render_lua(self.monitor_line("DP-1", initial), custom=True)
                result = self.run_decorations()
                self.assertEqual(result["on"][:4], [
                    "rgba(010203ff)", "rgba(778899ff)", "rgba(000000aa)", "rgba(222222aa)"])
                self.assertEqual(result["off"][:4], [
                    "rgba(010203ff) rgba(040506ff) 90deg",
                    "rgba(778899ff) rgba(aabbccff) 45deg",
                    "rgba(000000aa) rgba(111111aa) nildeg",
                    "rgba(222222aa) rgba(333333aa) nildeg"])

    def test_live_switch_considers_other_monitors_and_reverts(self):
        first = displays.monitor_to_config(MOCK_MONITORS[0])
        second = displays.monitor_to_config(MOCK_MONITORS[1])
        hdr_first = dict(first, cm="hdredid")

        displays.apply_configs_live([hdr_first], dry_run=True)
        self.assertEqual(self.hypr_calls(), [])

        tx = displays.SafeApplyTransaction([first, second], [hdr_first])
        tx.apply()
        self.assertTrue(any("demiarch_hdr_decorations.set(true)" in c for c in self.hypr_calls()))
        self.clear_hypr_log()

        live = json.loads(json.dumps(MOCK_MONITORS))
        live[0]["colorManagementPreset"] = "hdredid"
        self.set_monitors(live)
        displays.apply_configs_live([second])
        self.assertTrue(any("demiarch_hdr_decorations.set(true)" in c for c in self.hypr_calls()))

        self.clear_hypr_log()
        tx.revert()
        self.assertTrue(any("demiarch_hdr_decorations.set(false)" in c for c in self.hypr_calls()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
