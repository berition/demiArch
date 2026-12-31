#!/usr/bin/env python3
"""Login screen settings for ly (demiArch #140).

Checks the calm solid dA purple default in core/packages/ly/config.ini, the ly-settings
command line (status, get, set, preset, reset, validation, symlinks, the sudo boundary),
that desktop_ly_config keeps saved settings across converge, and the GTK3 Login Screen
window, including its inline sudo password prompt.

Everything runs on temporary copies with a temporary HOME and XDG directories, and a stub
sudo, so nothing touches the host. The GTK checks need a display.

  xvfb-run -a python3 core/tests/test-ly-settings-140.py
"""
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

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")
LY_PY = os.path.join(HYPR, "ly-settings.py")
LY_SH = os.path.join(HYPR, "ly-settings.sh")
DEFAULT = os.path.join(CORE, "packages", "ly", "config.ini")

LY_KEYS = set("""
allow_empty_password animation animation_frame_delay animation_timeout_sec asterisk auth_fails
battery_id auto_login_service auto_login_session auto_login_user bg bigclock bigclock_12hr
bigclock_seconds blank_box border_fg box_title brightness_down_cmd brightness_down_key
brightness_up_cmd brightness_up_key clear_password clock cmatrix_fg cmatrix_head_col
cmatrix_min_codepoint cmatrix_max_codepoint colormix_col1 colormix_col2 colormix_col3
custom_bind_width custom_sessions default_input doom_fire_height doom_fire_spread doom_top_color
doom_middle_color doom_bottom_color dur_file_path dur_offset_alignment dur_x_offset dur_y_offset
edge_margin error_bg error_fg fg full_color gameoflife_fg gameoflife_entropy_interval
gameoflife_frame_delay gameoflife_initial_density hibernate_cmd hibernate_key hide_borders
hide_key_hints hide_keyboard_locks hide_version_string inactivity_cmd inactivity_delay
initial_info_text input_len lang login_cmd login_defs_path logout_cmd ly_log margin_box_h
margin_box_v numlock path restart_cmd restart_key save service_name session_log setup_cmd shell
show_password_key show_tty shutdown_cmd shutdown_key sleep_cmd sleep_key start_cmd text_in_center
vi_default_mode vi_mode waylandsessions x_cmd x_vt xauth_cmd xinitrc xsessions
""".split())

# sudo stub: logs its arguments, and with -A asks SUDO_ASKPASS like sudo does, retrying up to
# three times on a wrong password. On success it makes the config folder writable again.
SUDO = r'''#!/usr/bin/env bash
log=${STUB_LOG:-/dev/null}
printf 'sudo %s\n' "$*" >> "$log"
ask=0
nonint=0
for a in "$@"; do
  [[ $a == -A ]] && ask=1
  [[ $a == -n ]] && nonint=1
done
if (( nonint )); then
  if [[ ${STUB_SUDO_CACHED:-0} != 1 ]]; then
    echo "sudo: a password is required" >&2
    exit 1
  fi
  while [[ ${1:-} == -* ]]; do shift; done
  if [[ ${1:-} == true ]]; then
    exit 0
  fi
  [[ -z ${STUB_CONF_DIR:-} ]] || chmod u+w "$STUB_CONF_DIR" "$STUB_CONF_DIR"/config.ini
  exec "$@"
fi
if (( ask )) && [[ -n ${SUDO_ASKPASS:-} ]]; then
  ok=0
  for try in 1 2 3; do
    if pw=$("$SUDO_ASKPASS" "[sudo] password for tester:"); then
      if [[ $pw == "${STUB_SUDO_PASSWORD:-secret}" ]]; then ok=1; break; fi
      echo "Sorry, try again." >&2
    else
      echo "sudo: no password was provided" >&2
      exit 1
    fi
  done
  (( ok )) || { echo "sudo: 3 incorrect password attempts" >&2; exit 1; }
fi
[[ -z ${STUB_CONF_DIR:-} ]] || chmod u+w "$STUB_CONF_DIR" "$STUB_CONF_DIR"/config.ini
while [[ ${1:-} == -* ]]; do shift; done
exec "$@"
'''


def parse(path):
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ly-settings-140-")
        self.home = os.path.join(self.tmp, "home")
        for d in ("home", "config", "state", "cache", "bin", "ly"):
            os.makedirs(os.path.join(self.tmp, d), exist_ok=True)
        self.config = os.path.join(self.tmp, "ly", "config.ini")
        shutil.copy(DEFAULT, self.config)
        self.env = dict(os.environ)
        self.env.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
            "XDG_CACHE_HOME": os.path.join(self.tmp, "cache"),
            "LY_CONFIG": self.config,
        })
        self.env.pop("SUDO_ASKPASS", None)

    def tearDown(self):
        for dirpath, dirs, _files in os.walk(self.tmp):
            for d in dirs:
                try:
                    os.chmod(os.path.join(dirpath, d), 0o755)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *args):
        return subprocess.run(["bash", LY_SH, *args], capture_output=True, text=True,
                              env=self.env, timeout=30)


class TestDefault(unittest.TestCase):
    def test_calm_solid_purple_default(self):
        v = parse(DEFAULT)
        self.assertEqual(v["animation"], "none")
        self.assertEqual(v["start_cmd"], "/etc/ly/demiarch-startup.sh")
        self.assertEqual(v["animation_frame_delay"], "60")
        self.assertEqual(v["colormix_col1"], "0x002a1d55")
        self.assertEqual(v["colormix_col2"], "0x003a2380")
        self.assertEqual(v["colormix_col3"], "0x00523886")
        self.assertEqual(v["bg"], "0x002a1d55")
        self.assertEqual(v["error_bg"], "0x002a1d55")
        cols = [int(v[k], 16) for k in ("colormix_col1", "colormix_col2", "colormix_col3")]
        for a in cols:
            for b in cols:
                for shift in (0, 8, 16):
                    self.assertLessEqual(abs(((a >> shift) & 255) - ((b >> shift) & 255)), 0x60)

    def test_only_ly_141_keys_and_valid_values(self):
        import re
        v = parse(DEFAULT)
        for k in v:
            self.assertIn(k, LY_KEYS, k)
        for k, val in v.items():
            if k in ("bg", "fg", "border_fg", "error_bg", "error_fg") or k.startswith("colormix_col"):
                self.assertRegex(val, r"^0x[0-9a-f]{8}$", k)
        self.assertIn(v["animation"], ("none", "doom", "matrix", "colormix", "gameoflife", "dur_file"))
        self.assertTrue(re.fullmatch(r"[0-9]+", v["animation_frame_delay"]))
        self.assertEqual(v["waylandsessions"], "/etc/ly/wayland-sessions")
        self.assertEqual(v["default_input"], "password")

    def test_registered_in_hub_and_deployed(self):
        entry = os.path.join(CORE, "desktops", "shared", "settings-apps", "demiarch-ly-settings.desktop")
        text = read(entry)
        self.assertIn("X-demiArch-Action=ly-settings.sh", text)
        self.assertIn("Name=Login Screen", text)
        links = read(os.path.join(CORE, "packages", "ly.conf"))
        self.assertIn("desktops/shared/hypr/ly-settings.sh:~/.config/hypr/ly-settings.sh", links)
        self.assertIn("desktops/shared/hypr/ly-settings.py:~/.config/hypr/ly-settings.py", links)
        self.assertTrue(os.access(LY_SH, os.X_OK))


class TestCli(Base):
    def test_status_and_get(self):
        res = self.cli("status")
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.strip().splitlines()
        self.assertEqual(lines[0], "animation = none")
        self.assertIn("bg = 0x002a1d55", lines)
        self.assertEqual(self.cli("status").stdout, res.stdout)
        self.assertEqual(self.cli("get", "animation_frame_delay").stdout, "60\n")
        self.assertEqual(self.cli("--config", self.config, "get", "bigclock").stdout, "en\n")
        self.assertNotEqual(self.cli("get", "waylandsessions").returncode, 0)
        self.assertEqual(self.cli("--help").returncode, 0)
        self.assertIn("--config PATH", self.cli("--help").stdout)

    def test_set_preserves_comments_and_other_lines(self):
        before = read(self.config).splitlines()
        res = self.cli("set", "hide_borders", "on")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, "hide_borders = true\n")
        after = read(self.config).splitlines()
        self.assertEqual(len(before), len(after))
        diff = [(a, b) for a, b in zip(before, after) if a != b]
        self.assertEqual(diff, [("hide_borders = false", "hide_borders = true")])
        self.assertEqual(stat.S_IMODE(os.stat(self.config).st_mode), 0o644)
        self.assertEqual(parse(self.config + ".demiarch-overrides"), {"hide_borders": "true"})
        leftovers = [f for f in os.listdir(os.path.dirname(self.config)) if f.startswith(".ly-settings-")]
        self.assertEqual(leftovers, [])

    def test_colors_normalized(self):
        self.assertEqual(self.cli("set", "fg", "#B9A8F7").stdout, "fg = 0x00b9a8f7\n")
        self.assertEqual(self.cli("set", "bg", "0x2A1D55").stdout, "bg = 0x002a1d55\n")

    def test_invalid_keys_and_values_rejected(self):
        before = read(self.config)
        cases = [
            ("set", "waylandsessions", "/tmp"),
            ("set", "no_such_key", "1"),
            ("set", "animation", "gradient"),
            ("set", "bg", "purple"),
            ("set", "bg", "0x123456789"),
            ("set", "hide_borders", "maybe"),
            ("set", "animation_frame_delay", "-1"),
            ("set", "animation_frame_delay", "70000"),
            ("set", "animation_timeout_sec", "5000"),
            ("set", "default_input", "root"),
            ("set", "bigclock", "de"),
            ("set", "clock", "a\nb"),
            ("set", "clock", "%H # hidden"),
            ("preset", "rainbow"),
        ]
        for args in cases:
            res = self.cli(*args)
            self.assertNotEqual(res.returncode, 0, args)
            self.assertIn("ly-settings:", res.stderr, args)
        self.assertEqual(read(self.config), before)
        self.assertFalse(os.path.exists(self.config + ".demiarch-overrides"))

    def test_numlock_validation_and_reset(self):
        self.assertIn("numlock\ttrue, false", self.cli("keys").stdout.splitlines())
        self.assertEqual(self.cli("get", "numlock").stdout, "true\n")
        for value, expected in (("off", "false"), ("on", "true"), ("false", "false")):
            res = self.cli("set", "numlock", value)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(parse(self.config)["numlock"], expected)
            self.assertEqual(parse(self.config + ".demiarch-overrides"), {"numlock": expected})
            self.assertEqual(json.loads(self.cli("--dump").stdout)["numlock"], expected)
        before = read(self.config)
        saved = read(self.config + ".demiarch-overrides")
        for value in ("maybe", "", "2", "true\nservice_name = other"):
            res = self.cli("set", "numlock", value)
            self.assertNotEqual(res.returncode, 0, value)
            self.assertIn("numlock must be true or false", res.stderr)
        self.assertEqual(read(self.config), before)
        self.assertEqual(read(self.config + ".demiarch-overrides"), saved)
        self.assertEqual(self.cli("preset", "solid-purple").returncode, 0)
        self.assertEqual(self.cli("get", "numlock").stdout, "false\n")
        self.assertEqual(self.cli("reset").returncode, 0)
        self.assertEqual(parse(self.config)["numlock"], "true")
        self.assertFalse(os.path.exists(self.config + ".demiarch-overrides"))

    def test_preset_and_reset(self):
        self.assertEqual(self.cli("presets").stdout.split(),
                         ["purple-gradient", "solid-purple", "colormix", "none"])
        self.assertEqual(self.cli("preset", "colormix").returncode, 0)
        self.assertEqual(self.cli("get", "animation_frame_delay").stdout, "5\n")
        self.assertEqual(json.loads(self.cli("--dump").stdout)["preset"], "colormix")
        self.cli("set", "clock", "null")
        res = self.cli("reset")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(parse(self.config), parse(DEFAULT))
        self.assertFalse(os.path.exists(self.config + ".demiarch-overrides"))
        self.assertEqual(json.loads(self.cli("--dump").stdout)["preset"], "solid-purple")

    def test_symlink_config_rejected(self):
        real = os.path.join(self.tmp, "real.ini")
        shutil.copy(DEFAULT, real)
        link = os.path.join(self.tmp, "ly", "link.ini")
        os.symlink(real, link)
        res = self.cli("--config", link, "set", "hide_borders", "true")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("symlink", res.stderr)
        self.assertEqual(parse(real)["hide_borders"], "false")

    def test_symlink_overrides_rejected(self):
        target = os.path.join(self.tmp, "elsewhere")
        open(target, "w").close()
        os.symlink(target, self.config + ".demiarch-overrides")
        res = self.cli("set", "hide_borders", "true")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("symlink", res.stderr)
        self.assertEqual(os.path.getsize(target), 0)

    def test_non_writable_reports_sudo_boundary(self):
        if os.geteuid() == 0:
            self.skipTest("root can write a read-only file")
        before = read(self.config)
        os.chmod(self.config, 0o444)
        res = self.cli("set", "hide_borders", "true")
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertIn("sudo", res.stderr)
        self.assertIn("sudo ~/.config/hypr/ly-settings.sh", res.stderr)
        self.assertEqual(read(self.config), before)
        self.assertEqual(self.cli("status").returncode, 0)

    def test_failed_reset_keeps_saved_settings(self):
        from unittest import mock
        self.assertEqual(self.cli("preset", "solid-purple").returncode, 0)
        ovr = self.config + ".demiarch-overrides"
        saved = read(ovr)
        before = read(self.config)
        spec = importlib.util.spec_from_file_location("ly_settings_reset", LY_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with mock.patch.object(mod, "atomic_write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                mod.save(self.config, reset=True)
        self.assertTrue(os.path.exists(ovr), "a failed reset must keep the saved settings")
        self.assertEqual(read(ovr), saved)
        self.assertEqual(read(self.config), before)
        self.assertEqual(self.cli("reset").returncode, 0)
        self.assertFalse(os.path.exists(ovr))


class TestConverge(Base):
    def converge_config(self, overrides=None, symlink=False):
        dest_dir = os.path.join(self.tmp, "root", "etc", "ly")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, "config.ini")
        ovr = dest + ".demiarch-overrides"
        if os.path.lexists(ovr):
            os.unlink(ovr)
        if symlink:
            os.symlink(overrides, ovr)
        elif overrides is not None:
            with open(ovr, "w") as fh:
                fh.write(overrides)
        script = ('source "$1/lib/common.sh"; source "$1/lib/state.sh"; '
                  'source "$1/lib/packages.sh"; source "$1/lib/desktop.sh"; '
                  'desktop_ly_config "$1/packages/ly/config.ini" "$2"')
        stubs = os.path.join(self.tmp, "bin")
        sudo = os.path.join(stubs, "sudo")
        with open(sudo, "w") as fh:
            fh.write('#!/usr/bin/env bash\n[[ $1 == -n ]] && shift\nexec "$@"\n')
        os.chmod(sudo, 0o755)
        env = dict(self.env, DEMIARCH_ROOT=CORE)
        env["PATH"] = stubs + os.pathsep + env["PATH"]
        res = subprocess.run(["bash", "-c", script, "_", CORE, dest], capture_output=True,
                             text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        return dest

    def test_saved_settings_survive_converge(self):
        self.assertEqual(self.cli("preset", "solid-purple").returncode, 0)
        self.assertEqual(self.cli("set", "hide_key_hints", "true").returncode, 0)
        dest = self.converge_config()
        self.assertEqual(parse(dest), parse(DEFAULT))
        saved = read(self.config + ".demiarch-overrides")
        dest = self.converge_config(saved)
        v = parse(dest)
        self.assertEqual(v["animation"], "none")
        self.assertEqual(v["bg"], "0x002a1d55")
        self.assertEqual(v["hide_key_hints"], "true")
        self.assertEqual(v["waylandsessions"], "/etc/ly/wayland-sessions")
        first = read(dest)
        self.assertIn("# Written by demiArch", first)
        dest = self.converge_config(saved)
        self.assertEqual(read(dest), first)

    def test_overrides_cannot_change_session_keys_and_symlink_ignored(self):
        dest = self.converge_config("waylandsessions = /usr/share/wayland-sessions\nhide_borders = true\n")
        v = parse(dest)
        self.assertEqual(v["waylandsessions"], "/etc/ly/wayland-sessions")
        self.assertEqual(v["hide_borders"], "true")
        other = os.path.join(self.tmp, "other-overrides")
        with open(other, "w") as fh:
            fh.write("animation = doom\n")
        dest = self.converge_config(other, symlink=True)
        self.assertEqual(parse(dest)["animation"], "none")

    def test_numlock_survives_converge_and_old_settings_get_default(self):
        legacy = "hide_borders = true\nclock = %H:%M\n"
        with open(self.config, "w", encoding="utf-8") as fh:
            fh.write(read(DEFAULT).replace("numlock = true\n", ""))
        with open(self.config + ".demiarch-overrides", "w", encoding="utf-8") as fh:
            fh.write(legacy)
        self.assertEqual(self.cli("get", "numlock").stdout, "true\n")
        dest = self.converge_config(legacy)
        self.assertEqual(parse(dest)["numlock"], "true")
        self.assertEqual(parse(dest)["hide_borders"], "true")
        self.assertEqual(parse(dest)["clock"], "%H:%M")

        self.assertEqual(self.cli("set", "bigclock_seconds", "true").returncode, 0)
        self.assertEqual(parse(self.config + ".demiarch-overrides"),
                         {"hide_borders": "true", "clock": "%H:%M", "bigclock_seconds": "true"})
        self.assertEqual(self.cli("get", "numlock").stdout, "true\n")

        for value in ("false", "true"):
            with self.subTest(value=value):
                self.assertEqual(self.cli("set", "numlock", value).returncode, 0)
                saved = read(self.config + ".demiarch-overrides")
                for _ in range(2):
                    dest = self.converge_config(saved)
                    v = parse(dest)
                    self.assertEqual(v["numlock"], value)
                    self.assertEqual(v["hide_borders"], "true")
                    self.assertEqual(v["clock"], "%H:%M")
                    self.assertEqual(read(dest).count("numlock ="), 1)

    def test_clock_with_ampersand_and_backslash_survives_verbatim(self):
        for clock in ("%a & %H:%M", "%H\\%M & x", "a&b \\1 \\&"):
            res = self.cli("set", "clock", clock)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(parse(self.config)["clock"], clock)
            saved = read(self.config + ".demiarch-overrides")
            dest = self.converge_config(saved)
            self.assertEqual(parse(dest)["clock"], clock)
            line = [l for l in read(dest).splitlines() if l.startswith("clock =")]
            self.assertEqual(line, ["clock = " + clock])


def load_module():
    spec = importlib.util.spec_from_file_location("ly_settings", LY_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestGui(Base):
    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version("Gtk", "3.0")
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
        cls.Gtk = Gtk
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("no display")
        sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        cls.dg = dg
        dg.init()
        cls.Gdk, cls.GLib = Gdk, GLib
        cls.mod = load_module()

    def setUp(self):
        super().setUp()
        self.saved_env = dict(os.environ)
        for k in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "LY_CONFIG"):
            os.environ[k] = self.env[k]
        self.app = self.mod.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, self.config)
        self.app.win.show_all()
        self.app.auth.hide()
        self.pump()

    def tearDown(self):
        self.app.on_destroy()
        self.app.win.destroy()
        self.pump()
        os.environ.clear()
        os.environ.update(self.saved_env)
        super().tearDown()

    def pump(self, seconds=0.2):
        end = time.time() + seconds
        while time.time() < end:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def wait_for(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.05)
            if cond():
                return True
        return False

    def open_prompt(self):
        self.assertTrue(self.app.model.dirty)
        self.app.apply_button.clicked()
        self.assertTrue(self.wait_for(lambda: self.app.auth.get_visible()), "inline prompt not shown")

    def submit(self, password="secret"):
        self.app.auth_entry.set_text(password)
        self.app.auth_confirm.clicked()

    def apply_direct(self):
        self.app.apply_button.clicked()
        self.assertTrue(self.wait_for(lambda: not self.app.busy))

    def test_loads_and_saves_directly(self):
        self.assertEqual(self.app.animation.get_active_id(), "none")
        self.assertEqual(self.app.frame_delay.get_value_as_int(), 60)
        self.assertEqual(self.app.colors["bg"][0].get_text(), "0x002a1d55")
        self.assertIn("solid-purple", self.app.preset_label.get_text())
        self.assertFalse(self.app.auth.get_visible())
        self.app.switches["hide_borders"].set_active(True)
        self.pump()
        self.assertEqual(parse(self.config)["hide_borders"], "false")
        self.apply_direct()
        self.assertEqual(parse(self.config)["hide_borders"], "true")
        self.assertTrue(self.app.switches["numlock"].get_active())
        self.app.switches["numlock"].set_active(False)
        self.pump()
        self.apply_direct()
        self.assertEqual(parse(self.config)["numlock"], "false")
        self.assertFalse(self.app.switches["numlock"].get_active())
        self.app.preset_buttons["solid-purple"].clicked()
        self.pump()
        self.assertEqual(parse(self.config)["animation"], "none")
        self.assertEqual(self.app.animation.get_active_id(), "none")
        self.assertEqual(parse(self.config)["numlock"], "false")
        self.app.on_reset()
        self.pump()
        self.assertEqual(parse(self.config)["numlock"], "false")
        self.assertTrue(self.app.model.dirty)
        self.apply_direct()
        self.assertEqual(parse(self.config)["animation"], "none")
        self.assertEqual(self.app.frame_delay.get_value_as_int(), 60)
        self.assertEqual(parse(self.config)["numlock"], "true")
        self.assertTrue(self.app.switches["numlock"].get_active())

    def stub_sudo(self):
        stub = os.path.join(self.tmp, "bin", "sudo")
        with open(stub, "w") as fh:
            fh.write(SUDO)
        os.chmod(stub, 0o755)
        self.log = os.path.join(self.tmp, "sudo.log")
        os.environ["PATH"] = os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"]
        os.environ["STUB_LOG"] = self.log
        os.environ["STUB_CONF_DIR"] = os.path.dirname(self.config)

    def need_password(self):
        if os.geteuid() == 0:
            self.skipTest("root writes the config directly")
        self.stub_sudo()
        os.chmod(self.config, 0o444)

    def test_inline_auth_success(self):
        self.need_password()
        self.app.switches["hide_borders"].set_active(True)
        self.open_prompt()
        self.assertFalse(self.app.auth_entry.get_visibility())
        self.assertIn("Enter your password", self.app.apply_status.get_text())
        self.submit()
        self.assertEqual(self.app.auth_entry.get_text(), "")
        self.assertTrue(self.wait_for(lambda: not self.app.busy))
        self.assertEqual(parse(self.config)["hide_borders"], "true")
        self.assertEqual(self.app.apply_status.get_text(), "Applied")
        self.assertFalse(self.app.auth.get_visible())
        self.assertIsNone(self.app.askpass_server)
        log = read(self.log)
        self.assertIn("sudo -k -A", log)
        self.assertNotIn("secret", log)

    def test_numlock_saves_through_inline_auth(self):
        self.need_password()
        self.app.switches["numlock"].set_active(False)
        self.open_prompt()
        self.submit()
        self.assertTrue(self.wait_for(lambda: not self.app.busy))
        self.assertEqual(parse(self.config)["numlock"], "false")
        self.assertEqual(parse(self.config + ".demiarch-overrides"), {"numlock": "false"})
        self.assertIn("apply numlock=false", read(self.log))

    def test_inline_auth_cancel_never_runs_sudo(self):
        """Canceling the sudo prompt (even repeatedly) must never invoke sudo or trip faillock."""
        self.need_password()
        for _ in range(4):
            self.app.switches["hide_borders"].set_active(True)
            self.open_prompt()
            # Submitting an empty password must also never invoke sudo.
            self.submit("")
            self.assertTrue(self.app.auth.get_visible())
            self.app.on_auth_cancel()
            self.assertTrue(self.wait_for(lambda: not self.app.busy))
            self.assertFalse(self.app.auth.get_visible())
            self.assertTrue(self.app.switches["hide_borders"].get_active(), "cancel keeps pending changes")
        log = read(self.log) if os.path.exists(self.log) else ""
        self.assertEqual(log, "", f"sudo was invoked before confirming: {log}")
        self.assertIsNone(self.app.askpass_server)
        self.assertIsNone(self.app.askpass_wrapper)

    def test_cached_sudo_still_shows_inline_prompt(self):
        """Apply is consistent even when sudo has a recent timestamp."""
        self.need_password()
        os.environ["STUB_SUDO_CACHED"] = "1"
        try:
            self.app.switches["hide_borders"].set_active(True)
            self.open_prompt()
            self.assertFalse(os.path.exists(self.log))
            self.submit()
            self.assertTrue(self.wait_for(lambda: not self.app.busy))
            self.assertFalse(self.app.auth.get_visible())
            self.assertEqual(parse(self.config)["hide_borders"], "true")
        finally:
            os.environ.pop("STUB_SUDO_CACHED", None)

    def test_inline_auth_wrong_password_retries_then_cancel(self):
        self.need_password()
        self.app.switches["blank_box"].set_active(False)
        self.open_prompt()
        self.submit("wrong")
        self.assertTrue(self.wait_for(lambda: self.app.auth.get_visible() and self.app.flow == "wrong_password"))
        self.assertIn("Wrong password", self.app.apply_status.get_text())
        self.app.on_auth_cancel()
        self.assertEqual(self.app.auth_entry.get_text(), "")
        self.assertTrue(self.wait_for(lambda: not self.app.busy))
        self.assertFalse(self.app.auth.get_visible())
        self.assertEqual(parse(self.config)["blank_box"], "true")
        self.assertTrue(self.app.model.dirty)
        self.app.discard_button.clicked()
        self.assertTrue(self.app.switches["blank_box"].get_active(), "discard restores the switch")
        self.assertIsNone(self.app.askpass_wrapper)

    def find_scroll(self):
        found = []

        def walk(widget):
            if isinstance(widget, self.Gtk.ScrolledWindow):
                found.append(widget)
            if isinstance(widget, self.Gtk.Container):
                for child in widget.get_children():
                    walk(child)

        walk(self.app.win)
        return found[0]

    def test_sudo_prompt_keeps_scroll_position(self):
        """A toggle that needs sudo shows the password prompt without jumping to the top."""
        self.need_password()
        self.app.win.resize(640, 400)
        self.pump(0.3)
        scroll = self.find_scroll()
        adj = scroll.get_vadjustment()
        self.assertGreater(adj.get_upper() - adj.get_page_size(), 200)
        target = min(700.0, adj.get_upper() - adj.get_page_size())
        adj.set_value(target)
        self.pump(0.2)
        before = adj.get_value()
        self.assertGreater(before, 100)
        self.assertFalse(self.app.auth.is_ancestor(scroll))
        self.app.switches["hide_borders"].set_active(True)
        self.open_prompt()
        self.pump(0.4)
        self.assertTrue(self.app.auth.get_mapped())
        self.assertTrue(self.app.auth_entry.has_focus() or self.app.win.get_focus() is self.app.auth_entry)
        self.assertAlmostEqual(adj.get_value(), before, delta=2.0)
        self.assertGreater(adj.get_value(), 100)


class TestStartup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ly-startup-140-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.script = os.path.join(CORE, "packages", "ly", "demiarch-startup.sh")
        self.config = os.path.join(self.tmp, "config.ini")
        shutil.copy(DEFAULT, self.config)
        self.marker = os.path.join(self.tmp, "original-ran")
        self.original = os.path.join(self.tmp, "startup.sh")
        with open(self.original, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n: > \"%s\"\nexit 7\n" % self.marker)
        os.chmod(self.original, 0o755)

    def run_startup(self, terminal=None):
        copy = os.path.join(self.tmp, "demiarch-startup.sh")
        text = read(self.script).replace("/etc/ly/startup.sh", self.original)
        if terminal is not None:
            text = text.replace('"/dev/tty"', repr(terminal))
        with open(copy, "w", encoding="utf-8") as fh:
            fh.write(text)
        return subprocess.run(["sh", "-c", "sh \"$0\" \"$1\"", copy, self.config],
                              capture_output=True, timeout=10, start_new_session=True)

    def simulate(self, mode):
        """Run the embedded palette program with a simulated virtual console."""
        sections = read(self.script).splitlines()
        first = next(n for n, line in enumerate(sections) if line == 'import fcntl')
        last = sections.index('PY', first)
        code = chr(10).join(sections[first:last])
        harness = r"""
import errno, fcntl, json, os, sys
mode, config, source = sys.argv[1:4]
events = []
real_open, real_close, real_write = os.open, os.close, os.write

def fake_open(path, flags, *args):
    if path != "/dev/tty":
        raise AssertionError("unexpected terminal: " + str(path))
    events.append(["open", path, bool(flags & os.O_NONBLOCK),
                   flags & os.O_ACCMODE == os.O_WRONLY])
    return 987

def fake_ioctl(fd, request, arg):
    events.append(["ioctl", fd, request])
    if mode == "rejected":
        raise OSError(errno.ENOTTY, "not a virtual console")
    return bytes(48)

def fake_write(fd, data):
    events.append(["write", fd, data.decode("ascii")])
    if mode == "blocked":
        raise BlockingIOError(errno.EAGAIN, "would block")
    if mode == "failed":
        raise OSError(errno.EIO, "write failed")
    return len(data)

def fake_close(fd):
    if fd != 987:
        real_close(fd)

os.open, os.write, os.close = fake_open, fake_write, fake_close
fcntl.ioctl = fake_ioctl
sys.argv = ["-", config]
exec(compile(source, "demiarch-startup.sh", "exec"), {"__name__": "__main__"})
real_write(1, json.dumps(events).encode())
"""
        res = subprocess.run([sys.executable, "-I", "-c", harness, mode, self.config, code],
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, "")
        import json
        return json.loads(res.stdout)

    def test_startup_script_is_installed_and_scoped(self):
        self.assertTrue(os.path.isfile(self.script))
        self.assertTrue(os.access(self.script, os.X_OK))
        setup = read(os.path.join(CORE, "lib", "desktop.sh"))
        self.assertIn("packages/ly/demiarch-startup.sh", setup)
        self.assertIn("/etc/ly/demiarch-startup.sh", setup)
        self.assertIn("original=/etc/ly/startup.sh", read(self.script))
        v = parse(DEFAULT)
        self.assertEqual(v["animation"], "none")
        self.assertNotEqual(v["animation"], "colormix")
        self.assertEqual(v["bg"], "0x002a1d55")
        self.assertEqual(v["start_cmd"], "/etc/ly/demiarch-startup.sh")

    def test_writes_purple_only_after_checking_linux_vt(self):
        events = self.simulate("vt")
        self.assertEqual(events, [
            ["open", "/dev/tty", True, True],
            ["ioctl", 987, 0x4B70],
            ["write", 987, chr(27) + "]P02a1d55"],
        ])
        events = self.simulate("rejected")
        self.assertEqual([e[0] for e in events], ["open", "ioctl"])

    def test_animated_background_leaves_palette_alone(self):
        with open(self.config, "w", encoding="utf-8") as fh:
            fh.write("animation = colormix\nbg = 0x002a1d55\n")
        self.assertEqual(self.simulate("vt"), [])

    def test_exit_zero_when_not_a_virtual_console(self):
        target = os.path.join(self.tmp, "not-a-vt")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("")
        res = self.run_startup(target)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, b"")
        self.assertEqual(res.stderr, b"")
        with open(target, "rb") as fh:
            self.assertEqual(fh.read(), b"")
        # The original ly startup script still ran, even though it returned 7.
        self.assertTrue(os.path.exists(self.marker))

        import pty
        master, slave = pty.openpty()
        try:
            res = self.run_startup(os.ttyname(slave))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stderr, b"")
            os.set_blocking(master, False)
            with self.assertRaises(BlockingIOError):
                os.read(master, 100)
        finally:
            os.close(master)
            os.close(slave)

        res = self.run_startup()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, b"")

    def test_exit_zero_when_write_fails(self):
        for mode in ("blocked", "failed"):
            with self.subTest(mode=mode):
                events = self.simulate(mode)
                self.assertEqual([e[0] for e in events], ["open", "ioctl", "write"])

        # Make the embedded program's write fail inside the complete script as well.
        copy = os.path.join(self.tmp, "failing.sh")
        text = read(self.script).replace("/etc/ly/startup.sh", self.original)
        text = text.replace('"/dev/tty"', repr(os.path.join(self.tmp, "terminal")))
        with open(os.path.join(self.tmp, "terminal"), "wb"):
            pass
        text = text.replace("fcntl.ioctl(fd, GIO_CMAP, bytes(48))", "pass")
        text = text.replace('os.write(fd, data.encode("ascii"))',
                            'open(%r, "wb").close()\n'
                            '        raise OSError("simulated write failure")'
                            % os.path.join(self.tmp, "write-attempted"))
        with open(copy, "w", encoding="utf-8") as fh:
            fh.write(text)
        res = subprocess.run(["sh", copy, self.config], capture_output=True, timeout=10)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "write-attempted")))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, b"")
        self.assertEqual(res.stderr, b"")

        res = self.run_startup(os.path.join(self.tmp, "missing", "terminal"))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
