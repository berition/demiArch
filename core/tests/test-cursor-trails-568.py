#!/usr/bin/env python3
"""Offline tests for cursor trail presets, simulation and read-only commands (#568)."""
import contextlib
import copy
import io
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
HYPR = ROOT / "core" / "desktops" / "shared" / "hypr"
sys.path.insert(0, str(HYPR))
import cursor_trails as ct


def png(width=2, height=2):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = (b"\x00" + b"\x80\x90\xa0\xff" * width) * height
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))


class CursorTrailsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.env = {
            "HOME": str(self.home),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "XDG_CONFIG_HOME": str(self.base / "config"),
            "XDG_DATA_HOME": str(self.base / "data"),
            "XDG_STATE_HOME": str(self.base / "state"),
            "XDG_RUNTIME_DIR": str(self.base / "runtime"),
        }
        self.user = Path(ct.paths(self.env)["user"])

    def minimal(self, mode="particles"):
        return {"version": 1, "name": "Test Trail", "mode": mode}

    def add(self, ident, data=None, directory=None):
        directory = self.user if directory is None else Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (ident + ".json")
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(json.dumps(self.minimal() if data is None else data), encoding="utf-8")
        return path

    def settings(self, data):
        path = Path(ct.paths(self.env)["settings"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = ct.main(list(args), environ=self.env)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def preset(self, mode):
        return ct.load_file(os.path.join(ct.BUILTIN_DIR, mode + ".json"))

    def test_builtin_presets_are_valid_and_calm(self):
        entries = ct.discover(self.env)
        self.assertEqual(list(entries), ["builtin:particles", "builtin:ribbon", "builtin:tether"])
        for mode in ct.MODES:
            entry = entries["builtin:" + mode]
            self.assertTrue(entry["valid"], entry["error"])
            self.assertEqual(entry["mode"], mode)
            self.assertLessEqual(entry["preset"]["opacity"], 0.5)
            self.assertEqual(entry["preset"]["colors"], "theme")

    def test_valid_presets_for_each_mode_fill_defaults(self):
        options = {
            "particles": {"shape": "star", "density": 20, "drift": [0, -20], "gravity": 40},
            "ribbon": {"length": 120, "start_width": 4, "taper": 0.5},
            "tether": {"points": 3, "length": 60, "slack": 0, "bounce": 1},
        }
        for mode in ct.MODES:
            with self.subTest(mode=mode):
                data = self.minimal(mode)
                original = copy.deepcopy(data)
                result = ct.validate(data)
                self.assertEqual(data, original)
                self.assertEqual(result["size"], 3)
                self.assertIn(mode, result)
                data[mode] = options[mode]
                data["colors"] = ["#123456", "#aBcDeF"]
                self.assertEqual(ct.validate(data)[mode], options[mode])

    def test_invalid_presets_for_each_mode(self):
        bad_options = {
            "particles": {"density": 101, "shape": "heart", "drift": [0], "gravity": True},
            "ribbon": {"length": 0, "start_width": 100, "taper": -0.1},
            "tether": {"points": 33, "length": 501, "slack": 2, "bounce": float("inf")},
        }
        for mode in ct.MODES:
            cases = [
                ({"version": 2}, "version"),
                ({"version": True}, "version"),
                ({"version": 1.0}, "version"),
                ({"command": "anything"}, "command: unknown field"),
                ({"size": 0}, "size"),
                ({"size": 10 ** 1000}, "size"),
                ({"opacity": float("nan")}, "opacity"),
                ({"lifetime_ms": 2001}, "lifetime_ms"),
                ({"colors": ["red"]}, "colors"),
                ({"colors": []}, "colors"),
                ({"name": ""}, "name"),
                ({"name": "bad\nname"}, "name"),
                ({mode: []}, mode),
                ({mode: {"unknown": 1}}, mode + ".unknown"),
            ]
            other = next(m for m in ct.MODES if m != mode)
            cases.append(({other: {}}, "not allowed"))
            for key, value in bad_options[mode].items():
                cases.append(({mode: {key: value}}, mode + "." + key))
            for change, expected in cases:
                with self.subTest(mode=mode, change=str(change)[:80]):
                    data = self.minimal(mode)
                    data.update(change)
                    with self.assertRaises(ct.TrailError) as caught:
                        ct.validate(data)
                    self.assertIn(expected, str(caught.exception))

    def test_rejects_invalid_and_oversized_files(self):
        cases = [
            b"{", b"\xff", b"[]", b'{"version":1,"version":1}',
            b'{"version":NaN}', b"[" * 5000 + b"]" * 5000,
            b" " * (ct.MAX_PRESET_BYTES + 1),
        ]
        for index, data in enumerate(cases):
            with self.subTest(index=index):
                path = self.add("bad", data)
                with self.assertRaises(ct.TrailError):
                    ct.load_file(path)
        missing = self.minimal()
        del missing["version"]
        with self.assertRaisesRegex(ct.TrailError, "version: required"):
            ct.validate(missing)
        with self.assertRaises(ct.TrailError):
            ct.load_file(self.add("bad name"))
        fifo = self.user / "pipe.json"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ct.TrailError, "regular file"):
            ct.load_file(fifo)

    def test_xdg_paths(self):
        custom = ct.paths(self.env)
        self.assertEqual(custom["user"], str(self.base / "data/demiarch/cursor-trails"))
        self.assertEqual(custom["settings"], str(self.base / "config/demiarch/cursor-trails.json"))
        self.assertEqual(custom["log"], str(self.base / "state/demiarch/cursor-trails.log"))
        for env in ({"HOME": str(self.home)},
                    {"HOME": str(self.home), "XDG_DATA_HOME": "", "XDG_CONFIG_HOME": "", "XDG_STATE_HOME": ""},
                    {"HOME": str(self.home), "XDG_DATA_HOME": "relative",
                     "XDG_CONFIG_HOME": "relative", "XDG_STATE_HOME": "relative"}):
            with self.subTest(env=env):
                result = ct.paths(env)
                self.assertEqual(result["user"], str(self.home / ".local/share/demiarch/cursor-trails"))
                self.assertEqual(result["settings"], str(self.home / ".config/demiarch/cursor-trails.json"))
                self.assertEqual(result["log"], str(self.home / ".local/state/demiarch/cursor-trails.log"))

    def test_duplicate_ids_require_qualified_names(self):
        self.add("ribbon", self.minimal("tether"))
        self.add("mine")
        entries = ct.discover(self.env)
        with self.assertRaisesRegex(ct.TrailError, "builtin:ribbon or user:ribbon"):
            ct.resolve(entries, "ribbon")
        self.assertEqual(ct.resolve(entries, "builtin:ribbon")["mode"], "ribbon")
        self.assertEqual(ct.resolve(entries, "user:ribbon")["mode"], "tether")
        self.assertEqual(ct.resolve(entries, "mine")["id"], "user:mine")

    def test_invalid_user_preset_does_not_hide_others(self):
        self.add("broken", b"{")
        self.add("good")
        (self.user / "ignore.png").write_bytes(png())
        code, out, _ = self.cli("list")
        self.assertEqual(code, 0)
        self.assertIn("user:broken\tinvalid", out)
        self.assertIn("user:good\tparticles", out)
        self.assertIn("builtin:ribbon", out)
        self.assertNotIn("ignore", out)
        code, out, _ = self.cli("list", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 5)

    def test_sprites(self):
        self.user.mkdir(parents=True)
        (self.user / "images").mkdir()
        (self.user / "images/dot.png").write_bytes(png())
        for mode in ("particles", "tether"):
            data = self.minimal(mode)
            data[mode] = {"sprite": "images/dot.png"}
            self.assertEqual(ct.load_file(self.add("sprite", data))[mode]["sprite"], "images/dot.png")
        data = self.minimal("ribbon")
        data["ribbon"] = {"sprite": "images/dot.png"}
        with self.assertRaisesRegex(ct.TrailError, "ribbon.sprite: unknown field"):
            ct.load_file(self.add("sprite", data))

        (self.user / "inside.png").symlink_to(self.user / "images/dot.png")
        data = self.minimal()
        data["particles"] = {"sprite": "inside.png"}
        ct.load_file(self.add("sprite", data))

    def test_unsafe_sprite_and_preset_paths(self):
        self.user.mkdir(parents=True)
        outside = self.base / "outside.png"
        outside.write_bytes(png())
        (self.user / "link.png").symlink_to(outside)
        (self.user / "linked").symlink_to(self.base, target_is_directory=True)
        (self.user / "bad.png").write_bytes(b"not a png")
        (self.user / "large.png").write_bytes(png(513, 1))
        unsafe = [str(outside), "../outside.png", "images/../../outside.png",
                  "..\\outside.png", "link.png", "linked/outside.png",
                  "missing.png", "bad.png", "large.png", "bad\x00.png", "image.jpg"]
        for mode in ("particles", "tether"):
            for sprite in unsafe:
                with self.subTest(mode=mode, sprite=sprite):
                    data = self.minimal(mode)
                    data[mode] = {"sprite": sprite}
                    with self.assertRaisesRegex(ct.TrailError, mode + ".sprite"):
                        ct.load_file(self.add("sprite", data))
        external = self.add("external", directory=self.base)
        (self.user / "external.json").symlink_to(external)
        good = self.add("good")
        (self.user / "internal.json").symlink_to(good)
        entries = ct.discover(self.env)
        self.assertFalse(entries["user:external"]["valid"])
        self.assertIn("leaves the preset folder", entries["user:external"]["error"])
        self.assertTrue(entries["user:internal"]["valid"])

    def test_status_default_and_fallback(self):
        code, out, err = self.cli("status")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out,
                         "enabled=no\nactive=no\ndaemon=stopped\nreason=disabled\npreset=builtin:ribbon\n"
                         "fps=0\nfps_limit=30\nlast_action=none\n")
        self.settings({"enabled": False, "preset": "user:gone"})
        result = ct.status(self.env)
        self.assertEqual(result["preset"], ct.DEFAULT_PRESET)
        self.assertIn("unknown preset", result["warnings"][0])
        self.add("gone", b"{")
        self.assertIn("invalid preset", ct.status(self.env)["warnings"][0])
        self.add("gone", self.minimal("tether"))
        self.assertEqual(ct.status(self.env)["preset"], "user:gone")
        self.assertEqual(ct.status(self.env)["warnings"], [])

        self.settings({"enabled": True, "preset": "particles"})
        result = ct.status(self.env)
        self.assertFalse(result["active"])
        self.assertEqual(result["reason"], "no-session")
        self.settings([1, 2])
        self.assertFalse(ct.status(self.env)["enabled"])
        self.assertTrue(ct.status(self.env)["warnings"])

    def test_cli_commands_and_errors(self):
        path = self.add("mine", self.minimal("tether"))
        code, out, _ = self.cli("show", "mine")
        self.assertEqual(code, 0)
        self.assertIn('tether.points=5', out)
        self.assertEqual(json.loads(self.cli("show", "mine", "--json")[1])["mode"], "tether")
        self.assertEqual(self.cli("validate", str(path))[0], 0)
        self.assertEqual(self.cli("validate", "mine")[1], "valid\tuser:mine\ttether\n")
        bare = os.path.relpath(path, os.getcwd())
        self.assertTrue(json.loads(self.cli("validate", bare, "--json")[1])["valid"])
        for mode in ct.MODES:
            first = self.cli("preview", mode, "--json")
            self.assertEqual(first[0], 0)
            self.assertEqual(first, self.cli("preview", mode, "--json"))
            self.assertGreater(json.loads(first[1])["points"], 0)
            self.assertIn("preview\t", self.cli("preview", mode)[1])
        code, out, _ = self.cli("validate", "missing", "--json")
        self.assertEqual(code, 1)
        self.assertIn("unknown preset", json.loads(out)["error"])
        for command in ("set", "config", "import", "edit", "remove", "unknown"):
            self.assertEqual(self.cli(command)[0], 2)

    def snapshot(self):
        result = {}
        for path in sorted(self.base.rglob("*")):
            info = path.lstat()
            result[str(path.relative_to(self.base))] = (
                info.st_mode, info.st_mtime_ns,
                path.read_bytes() if path.is_file() else None)
        return result

    def test_read_commands_create_no_files_or_processes(self):
        # Audit the actual CLI process, including writes inside the repository.
        script = r"""
import os, sys
def audit(event, args):
    if event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn",
                 "os.fork", "os.forkpty", "os.spawn", "os.mkdir", "os.remove",
                 "os.rename", "os.rmdir", "os.symlink", "os.link", "os.truncate",
                 "os.chmod", "os.chown", "os.utime", "os.chdir"):
        raise RuntimeError("unexpected write or process: " + event)
    if event == "open":
        mode, flags = args[1], args[2]
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)):
            raise RuntimeError("unexpected file write: " + str(args[0]))
sys.addaudithook(audit)
sys.path.insert(0, sys.argv[1])
import cursor_trails
commands = [["status"], ["list"], ["show", "ribbon"], ["validate", "ribbon"],
            ["preview", "particles"], ["preview", "tether"], ["validate", "missing"]]
if len(sys.argv) > 2:
    commands.append(["validate", sys.argv[2]])
for command in commands:
    for suffix in ([], ["--json"]):
        cursor_trails.main(command + suffix)
"""
        for populated in (False, True):
            with self.subTest(populated=populated):
                extra = []
                if populated:
                    self.user.mkdir(parents=True)
                    (self.user / "dot.png").write_bytes(png())
                    data = self.minimal()
                    data["particles"] = {"sprite": "dot.png"}
                    extra = [str(self.add("mine", data))]
                before = self.snapshot()
                repo_cache = set(HYPR.glob("**/__pycache__/*"))
                result = subprocess.run(
                    [sys.executable, "-B", "-c", script, str(HYPR), *extra],
                    env=self.env, cwd=self.base, text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(before, self.snapshot())
                self.assertEqual(repo_cache, set(HYPR.glob("**/__pycache__/*")))
        with mock.patch.object(ct.os, "system", side_effect=AssertionError("process")):
            self.assertEqual(self.cli("status")[0], 0)

    def test_dispatcher(self):
        commands = [
            (["status", "--json"], 0),
            (["list"], 0),
            (["show", "particles"], 0),
            (["validate", "tether"], 0),
            (["preview", "ribbon"], 0),
            (["--help"], 0),
            (["show", "missing"], 1),
        ]
        before = self.snapshot()
        for args, expected in commands:
            with self.subTest(args=args):
                result = subprocess.run(
                    [str(ROOT / "core/bin/demiarch"), "cursor-trails", *args],
                    env=self.env, cwd=self.base, text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                if args == ["status", "--json"]:
                    self.assertFalse(json.loads(result.stdout)["enabled"])
        self.assertEqual(before, self.snapshot())

    def test_simulation_is_deterministic_and_pure(self):
        positions = [[-100, -50], [-70, -40], [-20, -10], [30, 0], [80, 20]]
        for mode in ct.MODES:
            with self.subTest(mode=mode):
                preset = self.preset(mode)
                original = copy.deepcopy(preset)
                first = ct.simulate(preset, positions, 33)
                second = ct.simulate(preset, positions, 33)
                self.assertEqual(first, second)
                self.assertTrue(first["items"])
                saved = copy.deepcopy(first)
                ct.step(first, preset, [100, 40], 33)
                ct.step(first, preset, None, 33)
                self.assertEqual(first, saved)
                self.assertEqual(preset, original)
                self.assertEqual(ct.simulate(preset, positions[:2], 33),
                                 ct.step(ct.simulate(preset, positions[:1], 33), preset, positions[1], 33))
                json.dumps(first, allow_nan=False)

    def test_particle_motion_limits_and_expiration(self):
        data = self.minimal()
        data["particles"] = {"density": 10, "drift": [10, -20], "gravity": 30}
        preset = ct.validate(data)
        state = ct.step(None, preset, [0, 0], 100)
        self.assertEqual(state["items"], [])
        state = ct.step(state, preset, [100, 0], 100)
        self.assertEqual(len(state["items"]), 10)
        particle = state["items"][0]
        following = ct.step(state, preset, [100, 0], 100)
        moved = following["items"][0]
        self.assertAlmostEqual(moved["x"], particle["x"] + particle["vx"] * 0.1)
        self.assertAlmostEqual(moved["y"], particle["y"] + particle["vy"] * 0.1 + 0.5 * 30 * 0.01)
        self.assertLess(moved["opacity"], particle["opacity"])
        self.assertEqual(len(following["items"]), 10)
        self.assertEqual(ct.step(following, preset, [100, 0], 2000)["items"], [])

        preset["particles"]["density"] = 100
        state = ct.step(state, preset, [-1000000, 0], 33)
        self.assertEqual(len(state["items"]), ct.MAX_PARTICLES)
        self.assertTrue(all(0 <= item["opacity"] <= 1 for item in state["items"]))

    def test_ribbon_length_taper_and_expiration(self):
        preset = self.preset("ribbon")
        state = ct.simulate(preset, [[0, 0], [40, 0], [80, 0], [500, 0]], 33)
        items = state["items"]
        self.assertEqual([items[0]["x"], items[0]["y"]], [500, 0])
        length = sum(math.hypot(b["x"] - a["x"], b["y"] - a["y"]) for a, b in zip(items, items[1:]))
        self.assertAlmostEqual(length, 360)
        self.assertAlmostEqual(items[0]["width"], 9)
        self.assertAlmostEqual(items[-1]["width"], 0)
        faded = ct.step(state, preset, [500, 0], 100)
        self.assertLess(faded["items"][0]["opacity"], items[0]["opacity"])
        self.assertEqual(ct.step(faded, preset, None, 330)["items"], [])
        for i in range(200):
            state = ct.step(state, preset, [500 + i * 0.1, 0], 1)
        self.assertLessEqual(len(state["items"]), ct.MAX_RIBBON_POINTS)

    def test_tether_follows_with_bounded_length_and_fades(self):
        preset = self.preset("tether")
        state = ct.simulate(preset, [[0, 0], [200, 0], [300, 100]], 33)
        self.assertEqual(len(state["items"]), 5)
        leader = state["cursor"]
        for item in state["items"]:
            self.assertLessEqual(math.hypot(item["x"] - leader[0], item["y"] - leader[1]), 15 + 1e-6)
            leader = [item["x"], item["y"]]
        faded = ct.step(state, preset, [300, 100], 100)
        self.assertLess(faded["items"][0]["opacity"], state["items"][0]["opacity"])
        gone = ct.step(faded, preset, None, 600)
        self.assertEqual(gone["items"], [])
        restarted = ct.step(gone, preset, [310, 100], 33)
        self.assertEqual(len(restarted["items"]), 5)

        tight = copy.deepcopy(preset)
        tight["tether"]["slack"] = 0
        loose = copy.deepcopy(preset)
        loose["tether"]["slack"] = 1
        path = [[0, 0], [5, 0], [10, 0]]
        self.assertGreater(ct.simulate(tight, path, 33)["items"][0]["x"],
                           ct.simulate(loose, path, 33)["items"][0]["x"])

    def test_simulation_rejects_invalid_input_and_resets_mode(self):
        preset = self.preset("particles")
        for dt in (-1, float("nan"), float("inf"), True):
            with self.assertRaises(ct.TrailError):
                ct.step(None, preset, [0, 0], dt)
        for position in ([0], [0, float("nan")], "12", [False, 1]):
            with self.assertRaises(ct.TrailError):
                ct.step(None, preset, position, 10)
        state = ct.simulate(preset, [[0, 0], [100, 0]], 33)
        changed = ct.step(state, self.preset("ribbon"), [100, 0], 33)
        self.assertEqual(changed["mode"], "ribbon")
        self.assertEqual(changed["items"], [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
