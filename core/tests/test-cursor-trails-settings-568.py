#!/usr/bin/env python3
"""Offline tests for saved cursor trail settings and editing commands (#568)."""
import importlib.util
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("cursor_trails_core_tests", HERE / "test-cursor-trails-568.py")
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)
ct = core.ct


class CursorTrailSettingsTest(unittest.TestCase):
    def setUp(self):
        self.base_test = core.CursorTrailsTest("test_xdg_paths")
        self.base_test.setUp()
        self.addCleanup(self.base_test.doCleanups)
        self.env = self.base_test.env
        self.user = self.base_test.user
        self.locations = {key: Path(value) for key, value in ct.paths(self.env).items()}
        self.settings_path = self.locations["settings"]
        self.log_path = self.locations["log"]

    def ok(self, *args):
        code, out, err = self.base_test.cli(*args)
        self.assertEqual((code, err), (0, ""), (args, out, err))
        return out

    def fail(self, *args):
        before = self.base_test.snapshot()
        code, out, err = self.base_test.cli(*args)
        self.assertEqual(code, 1, (args, out, err))
        self.assertEqual(before, self.base_test.snapshot(), args)
        return out + err

    def saved(self):
        return json.loads(self.settings_path.read_text())

    def logs(self):
        return [json.loads(line) for line in self.log_path.read_text().splitlines()]

    def test_enable_disable_and_select_only_save_settings(self):
        self.assertFalse(json.loads(self.ok("status", "--json"))["enabled"])
        with mock.patch("subprocess.Popen", side_effect=AssertionError("unexpected process")), \
                mock.patch("os.system", side_effect=AssertionError("unexpected process")):
            self.ok("set", "particles")
            self.assertFalse(self.saved()["enabled"])
            self.ok("on")
            state = json.loads(self.ok("status", "--json"))
            self.assertTrue(state["enabled"])
            self.assertFalse(state["active"])
            self.assertEqual(state["reason"], "no-session")
            self.assertEqual(state["preset"], "builtin:particles")
            self.ok("off")
        self.assertFalse(self.saved()["enabled"])
        self.assertEqual(self.saved()["preset"], "builtin:particles")

    def test_config_modes_and_validation(self):
        for mode, target, amount, invalid in (
            ("particles", ("particles", "density"), 20, 101),
            ("ribbon", ("ribbon", "length"), 200, 501),
            ("tether", ("tether", "length"), 120, 9),
        ):
            with self.subTest(mode=mode):
                self.ok("set", mode)
                self.ok("config", "size", "6")
                self.ok("config", "amount", str(amount))
                self.ok("config", "fade", "800")
                self.ok("config", "fps", "60")
                saved = self.saved()
                entries = ct.discover(self.env)
                effective = ct.effective_preset(entries, saved["preset"], saved["overrides"])
                self.assertEqual(effective["size"], 6)
                self.assertEqual(effective[target[0]][target[1]], amount)
                self.assertEqual(effective["lifetime_ms"], 800)
                self.assertEqual(saved["fps"], 60)
                self.fail("config", "amount", str(invalid))
        for key, value in (
            ("size", "0"), ("size", "33"), ("size", "true"), ("size", "null"),
            ("size", "NaN"), ("fade", "2001"), ("fade", "99"), ("fps", "61"),
            ("fps", "0"), ("fps", "20.5"), ("fps", "false"), ("unknown", "1"),
        ):
            with self.subTest(key=key, value=value):
                self.fail("config", key, value)
        state = json.loads(self.ok("status", "--json"))
        self.assertEqual(state["overrides"], {"size": 6, "amount": 120, "fade": 800})
        self.ok("config", "size", "default")
        self.assertNotIn("size", self.saved()["overrides"])
        self.ok("config", "amount", "200")
        out = self.ok("set", "particles")
        self.assertIn("overrides.amount: 200 -> null", out)
        self.assertEqual(self.saved()["overrides"], {"fade": 800})
        self.fail("set", "missing")

    def test_import_edit_and_remove(self):
        self.ok("import", "builtin:particles", "--name", "mine")
        self.assertEqual(ct.load_file(self.user / "mine.json"), self.base_test.preset("particles"))
        self.assertFalse(self.settings_path.exists())
        self.fail("import", "builtin:particles", "--name", "mine")
        self.fail("import", "builtin:particles", "--name", "../escape")
        self.ok("edit", "mine", "name", "My Stars")
        self.ok("edit", "mine", "particles.shape", "star")
        self.ok("edit", "mine", "gravity", "-20")
        self.ok("edit", "mine", "particles.drift", "[1, -2]")
        self.ok("edit", "mine", "colors", '["#A0B0C0"]')
        data = ct.load_file(self.user / "mine.json")
        self.assertEqual(data["name"], "My Stars")
        self.assertEqual(data["particles"]["shape"], "star")
        self.assertEqual(data["particles"]["gravity"], -20)
        self.assertEqual(data["particles"]["drift"], [1, -2])
        self.assertEqual(data["colors"], ["#A0B0C0"])
        for key, value in (
            ("size", "100"), ("opacity", "false"), ("version", "1"),
            ("mode", "ribbon"), ("ribbon.length", "50"), ("particles.shape", "wrong"),
            ("particles.sprite", "../outside.png"), ("colors", '["red"]'), ("name", ""),
        ):
            with self.subTest(key=key, value=value):
                self.fail("edit", "mine", key, value)
        self.fail("edit", "builtin:ribbon", "size", "4")
        self.fail("remove", "builtin:ribbon")
        self.ok("set", "mine")
        self.ok("on")
        self.ok("remove", "user:mine")
        self.assertFalse((self.user / "mine.json").exists())
        self.assertEqual(self.saved()["preset"], ct.DEFAULT_PRESET)
        self.assertTrue(self.saved()["enabled"])
        self.base_test.add("broken", b"{")
        self.ok("remove", "user:broken")
        self.assertFalse((self.user / "broken.json").exists())

    def test_import_copies_sprites_and_rejects_invalid_files(self):
        source = self.base_test.base / "source"
        (source / "images").mkdir(parents=True)
        image = core.png()
        (source / "images/dot.png").write_bytes(image)
        data = self.base_test.minimal()
        data["particles"] = {"sprite": "images/dot.png"}
        path = self.base_test.add("sprite", data, directory=source)
        self.ok("import", str(path))
        self.assertEqual((self.user / "images/dot.png").read_bytes(), image)
        self.ok("import", "user:sprite", "--name", "copy")
        (source / "images/dot.png").write_bytes(core.png(3, 3))
        self.fail("import", str(path), "--name", "conflict")
        bad = self.base_test.add("bad", {"version": 1, "name": "Bad", "mode": "unknown"}, source)
        self.fail("import", str(bad))
        outside = self.base_test.base / "outside"
        outside.mkdir()
        (self.user / "linked").symlink_to(outside, target_is_directory=True)
        data["particles"]["sprite"] = "linked/dot.png"
        (source / "linked").mkdir()
        (source / "linked/dot.png").write_bytes(image)
        self.base_test.add("linked-import", data, directory=source)
        self.fail("import", str(source / "linked-import.json"))
        self.assertEqual(list(outside.iterdir()), [])
        self.ok("edit", "copy", "particles.sprite", "null")
        self.assertNotIn("sprite", ct.load_file(self.user / "copy.json")["particles"])

    def test_dry_run_writes_nothing(self):
        commands = [
            ("on",), ("off",), ("set", "particles"), ("config", "size", "5"),
            ("import", "builtin:tether", "--name", "copy"),
            ("edit", "mine", "size", "4"), ("remove", "mine"), ("reset",),
        ]
        self.ok("import", "builtin:ribbon", "--name", "mine")
        before = self.base_test.snapshot()
        for command in commands:
            with self.subTest(command=command):
                out = self.ok(*command, "--dry-run")
                self.assertTrue(out.startswith("dry-run\t" + command[0] + "\t"), out)
                result = json.loads(self.ok(*command, "--dry-run", "--json"))
                self.assertTrue(result["dry_run"])
                self.assertEqual(result["action"], command[0])
                self.assertEqual(before, self.base_test.snapshot())

    def test_dry_run_on_fresh_home_and_daemon_transitions(self):
        before = self.base_test.snapshot()
        for command in (("on",), ("off",), ("set", "ribbon"), ("config", "fps", "20"),
                        ("import", "ribbon"), ("reset",)):
            self.ok(*command, "--dry-run")
        self.assertEqual(before, self.base_test.snapshot())
        self.assertEqual(json.loads(self.ok("on", "--dry-run", "--json"))["daemon"], "start")
        reduced = self.locations["reduced_effects"]
        reduced.parent.mkdir(parents=True)
        reduced.write_text('{"enabled": true}')
        self.assertEqual(json.loads(self.ok("on", "--dry-run", "--json"))["daemon"], "none")
        reduced.unlink()
        self.ok("on")
        self.assertEqual(json.loads(self.ok("off", "--dry-run", "--json"))["daemon"], "stop")

    def test_atomic_save_preserves_previous_file_on_failure(self):
        self.ok("on")
        previous = self.settings_path.read_bytes()
        inode = self.settings_path.stat().st_ino
        real_replace = os.replace
        seen = []

        def replace(src, dst):
            seen.append(Path(dst))
            self.assertEqual(Path(src).parent, Path(dst).parent)
            if Path(dst) == self.settings_path:
                self.assertEqual(self.settings_path.read_bytes(), previous)
                self.assertFalse(json.loads(Path(src).read_text())["enabled"])
            return real_replace(src, dst)

        with mock.patch.object(ct.os, "replace", side_effect=replace):
            self.ok("off")
        self.assertIn(self.settings_path, seen)
        self.assertNotEqual(self.settings_path.stat().st_ino, inode)
        self.assertEqual(stat.S_IMODE(self.settings_path.stat().st_mode), 0o600)
        previous = self.settings_path.read_bytes()
        previous_log = self.log_path.read_bytes()
        with mock.patch.object(ct.os, "replace", side_effect=OSError("simulated failure")):
            code, _out, err = self.base_test.cli("on")
        self.assertEqual(code, 1)
        self.assertIn("simulated failure", err)
        self.assertEqual(self.settings_path.read_bytes(), previous)
        self.assertEqual(self.log_path.read_bytes(), previous_log)
        self.assertEqual(list(self.base_test.base.rglob(".cursor-trails.*")), [])

    def test_failed_import_rolls_back_copied_sprite(self):
        source = self.base_test.base / "source"
        source.mkdir()
        (source / "dot.png").write_bytes(core.png())
        data = self.base_test.minimal()
        data["particles"] = {"sprite": "dot.png"}
        path = self.base_test.add("mine", data, directory=source)
        real = ct._atomic_write

        def fail_preset(target, content):
            if Path(target) == self.user / "mine.json":
                raise OSError("simulated failure")
            return real(target, content)

        with mock.patch.object(ct, "_atomic_write", side_effect=fail_preset):
            code, _out, _err = self.base_test.cli("import", str(path))
        self.assertEqual(code, 1)
        self.assertFalse((self.user / "dot.png").exists())
        self.assertFalse((self.user / "mine.json").exists())
        self.assertFalse(self.log_path.exists())

    def test_log_entries_rotation_and_status(self):
        self.assertEqual(self.ok("log"), "last_action=none\n")
        self.assertEqual(self.ok("log", "--json"), "[]\n")
        self.ok("on")
        entry = self.logs()[-1]
        self.assertEqual(set(entry), {"time", "action", "detail", "result"})
        self.assertEqual(entry["action"], "on")
        self.assertEqual(entry["detail"], "enabled: false -> true")
        self.assertEqual(entry["result"], "ok")
        for value in range(1, 23):
            self.ok("config", "fps", str(value))
        entries = self.logs()
        self.assertEqual(len(entries), 20)
        self.assertEqual(entries[0]["detail"], "fps: 2 -> 3")
        self.assertEqual(entries[-1]["detail"], "fps: 21 -> 22")
        self.assertEqual(json.loads(self.ok("log", "--json")), entries)
        self.assertEqual(len(self.ok("log").splitlines()), 20)
        self.assertIn("last_action=config: fps: 21 -> 22\n", self.ok("status"))
        self.fail("config", "fps", "0")

    def test_default_xdg_state_and_config_paths(self):
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
            self.env[key] = "relative"
        self.ok("on")
        home = self.base_test.home
        self.assertTrue((home / ".config/demiarch/cursor-trails.json").is_file())
        self.assertTrue((home / ".local/state/demiarch/cursor-trails.log").is_file())

    def test_reset_restores_defaults_and_keeps_user_presets(self):
        self.ok("import", "builtin:tether", "--name", "mine")
        self.ok("set", "mine")
        self.ok("config", "size", "8")
        self.ok("config", "fps", "60")
        self.ok("on")
        self.ok("reset")
        self.assertEqual(self.saved(), ct.default_settings())
        self.assertTrue((self.user / "mine.json").exists())
        self.assertEqual(self.logs()[-1]["action"], "reset")
        self.settings_path.write_bytes(b"x" * (ct.MAX_PRESET_BYTES + 1))
        self.fail("on")
        self.ok("reset")
        self.assertEqual(self.saved(), ct.default_settings())
        self.assertEqual(json.loads(self.ok("status", "--json"))["warnings"], [])

    def test_refuses_symlinked_settings_and_logs(self):
        outside = self.base_test.base / "outside.json"
        outside.write_text("{}")
        self.settings_path.parent.mkdir(parents=True)
        self.settings_path.symlink_to(outside)
        self.fail("on")
        self.fail("reset")
        self.settings_path.unlink()
        self.log_path.parent.mkdir(parents=True)
        self.log_path.symlink_to(outside)
        self.fail("on")
        self.assertEqual(outside.read_text(), "{}")

    def test_stable_text_and_json_output(self):
        self.assertEqual(self.ok("on", "--dry-run"),
                         "dry-run\ton\tenabled: false -> true\tdaemon=start\n")
        self.assertEqual(json.loads(self.ok("on", "--json")), {
            "action": "on", "dry_run": False,
            "changes": [{"field": "enabled", "before": False, "after": True}],
            "daemon": "start",
        })
        self.assertEqual(self.ok("on"), "on\tunchanged\tdaemon=none\n")
        self.assertEqual(self.ok("config", "size", "4"),
                         "config\toverrides.size: null -> 4\tdaemon=none\n")
        self.assertEqual(self.ok("import", "tether", "--name", "mine"),
                         'import\tuser:mine: null -> "Soft Tether"\tdaemon=none\n')
        error = json.loads(self.fail("set", "missing", "--json"))
        self.assertIn("unknown preset", error["error"])


    def effective(self):
        saved = ct._saved(str(self.settings_path))
        return saved, ct.effective_preset(ct.discover(self.env), saved["preset"], saved["overrides"])

    def test_fresh_and_reset_config_use_ribbon_defaults(self):
        for reset in (False, True):
            with self.subTest(reset=reset):
                if reset:
                    self.ok("on")
                    self.ok("config", "size", "14")
                    self.ok("reset")
                saved, preset = self.effective()
                self.assertEqual(saved, {"version": 1, "enabled": False, "preset": "builtin:ribbon",
                                         "fps": 30, "overrides": {}})
                self.assertEqual(preset, {
                    "version": 1, "name": "Soft Ribbon", "mode": "ribbon", "colors": "theme",
                    "size": 9, "opacity": 0.4, "lifetime_ms": 330,
                    "ribbon": {"length": 360, "start_width": 9, "taper": 1},
                })
                self.assertEqual(ct.validate(preset), preset)

    def test_previous_overrides_match_new_ribbon_defaults(self):
        fresh_saved, fresh = self.effective()
        overrides = {"amount": 360, "fade": 330, "size": 9}
        old = {"version": 1, "enabled": False, "preset": "builtin:ribbon",
               "fps": 30, "overrides": overrides}
        self.base_test.settings(old)
        saved, preset = self.effective()
        self.assertEqual((saved["enabled"], saved["preset"], saved["fps"]),
                         (fresh_saved["enabled"], fresh_saved["preset"], fresh_saved["fps"]))
        self.assertEqual(preset, fresh)
        previous = ct.validate({
            "version": 1, "name": "Soft Ribbon", "mode": "ribbon", "colors": "theme",
            "size": 3, "opacity": 0.4, "lifetime_ms": 350,
            "ribbon": {"length": 90, "start_width": 5, "taper": 1},
        })
        self.assertEqual(ct.apply_overrides(previous, overrides), fresh)

    def test_modified_compares_with_shipped_defaults(self):
        def modified():
            entries = ct.discover(self.env)
            state = ct.status(self.env, runtime=False)
            preset = ct.effective_preset(entries, state["preset"], state.get("overrides", {}))
            return ct.settings_modified(state, entries, preset)

        self.assertFalse(modified())
        self.assertFalse(self.settings_path.exists())
        self.base_test.settings({"version": 1, "enabled": False, "preset": "builtin:ribbon",
                                 "fps": 30, "overrides": {"amount": 360, "fade": 330, "size": 9}})
        self.assertFalse(modified())
        for command in (
            ("on",), ("set", "particles"), ("config", "size", "5"),
            ("config", "amount", "90"), ("config", "fade", "350"), ("config", "fps", "60"),
        ):
            with self.subTest(command=command):
                self.ok("reset")
                self.ok(*command)
                self.assertTrue(modified())
                self.ok("reset")
                self.assertFalse(modified())

    def test_size_applies_to_default_ribbon(self):
        with mock.patch.dict(sys.modules, {"cursor_trails": ct}):
            import cursor_trails_daemon as daemon

            def ribbon():
                entries = ct.discover(self.env)
                saved = ct._saved(str(self.settings_path))
                preset = ct.effective_preset(entries, saved["preset"], saved["overrides"])
                state = ct.simulate(preset, [[0, 0], [30, 0], [60, 0]], 30)
                return preset, state["items"][0]["width"], daemon.ribbon_geometry(state["items"], preset)[0]["width"]

            preset, simulated, rendered = ribbon()
            self.assertEqual((preset["mode"], simulated, rendered), ("ribbon", 9, 9))
            self.ok("on")
            self.ok("config", "size", "14")
            preset, simulated, rendered = ribbon()
            self.assertEqual((preset["ribbon"]["start_width"], simulated, rendered), (14, 14, 14))
            with mock.patch.object(daemon, "ct", ct):
                self.assertEqual(daemon.load_config(self.env)["preset"]["ribbon"]["start_width"], 14)
            self.ok("config", "size", "default")
            preset, simulated, rendered = ribbon()
            self.assertEqual((simulated, rendered), (9, 9))

if __name__ == "__main__":
    unittest.main(verbosity=1)
