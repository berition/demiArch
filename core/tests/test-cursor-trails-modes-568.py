#!/usr/bin/env python3
"""Tests for ribbon and tether trails and PNG sprites (#568)."""
import copy
import importlib.util
import json
import math
import os
import shutil
import struct
import sys
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "cursor_trails_overlay_tests", ROOT / "core" / "tests" / "test-cursor-trails-overlay-568.py")
overlay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overlay)
ct, daemon = overlay.ct, overlay.daemon


def preset(mode, **values):
    data = {"version": 1, "name": "Test " + mode, "mode": mode,
            "colors": ["#FF0000"], "opacity": 0.8}
    data.update(values)
    return ct.defaults(data)


def png(width=4, height=4, color=(0, 255, 0, 255), broken=False):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    rows = (b"\x00" + bytes(color) * width) * height
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", b"broken" if broken else zlib.compress(rows))
            + chunk(b"IEND", b""))


class FakeDecoder:
    class Error(Exception):
        pass

    def __init__(self):
        self.calls = 0
        outer = self

        class Surface:
            @staticmethod
            def create_from_png(stream):
                outer.calls += 1
                data = stream.read()
                if b"broken" in data:
                    raise FakeDecoder.Error("cannot decode PNG")
                width, height = struct.unpack(">II", data[16:24])
                return SimpleNamespace(get_width=lambda: width, get_height=lambda: height)

        self.ImageSurface = Surface


class GeometryTest(unittest.TestCase):
    def test_ribbon_smoothing_taper_and_fade(self):
        p = preset("ribbon", size=3, lifetime_ms=400,
                   ribbon={"length": 200, "start_width": 12, "taper": 1})
        state = ct.simulate(p, [[100, 100], [140, 100], [160, 140]], 33)
        geometry = daemon.ribbon_geometry(state["items"], p)
        self.assertEqual((geometry[0]["x"], geometry[0]["y"]), (160, 140))
        self.assertEqual((geometry[-1]["x"], geometry[-1]["y"]), (100, 100))
        self.assertGreater(len(geometry), len(state["items"]))
        self.assertAlmostEqual(geometry[0]["width"], 12)
        self.assertAlmostEqual(geometry[0]["opacity"], 0.8)
        for a, b in zip(geometry, geometry[1:]):
            self.assertLessEqual(b["width"], a["width"] + 1e-9)
            self.assertLessEqual(b["opacity"], a["opacity"] + 1e-9)

        faded = ct.step(state, p, [160, 140], 200)
        half = daemon.ribbon_geometry(faded["items"], p)
        self.assertAlmostEqual(half[0]["opacity"], 0.4)
        self.assertTrue(all(point["opacity"] <= 0.4 for point in half))
        self.assertEqual(daemon.ribbon_geometry(
            ct.step(faded, p, [160, 140], 200)["items"], p), [])

        straight = copy.deepcopy(p)
        straight["ribbon"]["taper"] = 0
        flat = daemon.ribbon_geometry(state["items"], straight)
        self.assertTrue(all(point["width"] == 12 for point in flat))
        left, right = daemon.trail_edges(flat)[0]
        self.assertAlmostEqual(math.dist(left, right), 12)

    def test_ribbon_length_and_degenerate_paths(self):
        p = preset("ribbon", ribbon={"length": 50, "start_width": 8, "taper": 1})
        state = ct.simulate(p, [[-100, 20], [100, 20]], 33)
        geometry = daemon.ribbon_geometry(state["items"], p)
        self.assertAlmostEqual(math.dist(
            (geometry[0]["x"], geometry[0]["y"]),
            (geometry[-1]["x"], geometry[-1]["y"])), 50)
        self.assertAlmostEqual(geometry[-1]["width"], 0)
        self.assertAlmostEqual(geometry[-1]["opacity"], 0)
        self.assertEqual(daemon.smooth_path([(3, 3), (3, 3)]), [(3, 3)])
        duplicate = [dict(state["items"][0]), dict(state["items"][0])]
        self.assertEqual(daemon.ribbon_geometry(duplicate, p), [])
        for point in daemon.smooth_path([(0, 0), (10, 0), (0, 0), (20, 10)]):
            self.assertTrue(all(math.isfinite(value) for value in point))

    def test_tether_spring_follows_and_settles(self):
        def simulate(bounce):
            p = preset("tether", lifetime_ms=2000,
                       tether={"points": 1, "length": 200, "slack": 0, "bounce": bounce})
            state = ct.simulate(p, [[0, 0], [100, 0]], 33)
            first = state["items"][0]
            self.assertGreater(first["x"], 0)
            self.assertLess(first["x"], 100)
            self.assertGreater(first["vx"], 0)
            line = daemon.tether_geometry(state["items"], p, state["cursor"])
            self.assertEqual((line[0]["x"], line[0]["y"]), (100, 0))
            self.assertEqual((line[-1]["x"], line[-1]["y"]), (first["x"], first["y"]))
            initial_velocity = first["vx"]
            positions = []
            for _ in range(60):
                state = ct.step(state, p, [100, 0], 1000 / 30)
                positions.append(state["items"][0]["x"])
            final = state["items"][0]
            self.assertAlmostEqual(final["x"], 100, delta=0.5)
            self.assertAlmostEqual(final["y"], 0, delta=0.01)
            self.assertLess(abs(final["vx"]), initial_velocity / 10)
            return positions

        simulate(0)
        bouncy = simulate(1)
        self.assertGreater(max(bouncy), 100)

        p = preset("tether", tether={"points": 3, "length": 60, "slack": 1, "bounce": 0})
        # Movement shorter than the available slack does not pull the chain.
        state = ct.simulate(p, [[0, 0], [10, 0]], 33)
        self.assertEqual([(i["x"], i["y"]) for i in state["items"]], [(0, 0)] * 3)
        state = ct.step(state, p, [500, 0], 33)
        leader = state["cursor"]
        for item in state["items"]:
            self.assertLessEqual(math.dist(leader, [item["x"], item["y"]]), 20 + 1e-9)
            leader = [item["x"], item["y"]]
        state = ct.step(state, p, [500, 0], p["lifetime_ms"])
        self.assertEqual(daemon.tether_geometry(state["items"], p, state["cursor"]), [])

    def test_render_caps(self):
        item = {"x": 10, "y": 10, "age_ms": 0, "width": 80,
                "opacity": 0.8, "color": "#FF0000"}
        for mode, limit in (("particles", 120), ("ribbon", 128), ("tether", 32)):
            with self.subTest(mode=mode):
                p = preset(mode, lifetime_ms=2000)
                self.assertEqual(len(daemon.bounded_items([dict(item) for _ in range(300)], p)),
                                 limit)
                self.assertEqual(daemon.bounded_items([dict(item, age_ms=2000)], p), [])
        p = preset("ribbon", ribbon={"length": 500, "start_width": 32, "taper": 0})
        items = [dict(item, x=i * 4) for i in range(300)]
        geometry = daemon.ribbon_geometry(items, p)
        self.assertLessEqual(len(geometry), 128 * 4)
        self.assertTrue(all(point["width"] <= 32 for point in geometry))
        self.assertEqual(daemon.frame_limit(60, battery=True), 20)
        self.assertEqual(daemon.frame_limit(100), ct.DEFAULT_FPS)


class SpriteTest(overlay.Base):
    def setUp(self):
        super().setUp()
        self.user = Path(ct.paths(self.env)["user"])
        (self.user / "images").mkdir(parents=True)
        self.image = self.user / "images" / "sprite.png"
        self.image.write_bytes(png())

    def add_preset(self, mode="particles", sprite="images/sprite.png", ident="mine"):
        section = {mode: {"sprite": sprite}}
        if mode == "particles":
            section[mode].update(shape="star", density=100)
        p = {"version": 1, "name": "Image trail", "mode": mode,
             "colors": ["#FF0000"], "size": 12, "opacity": 1, **section}
        (self.user / (ident + ".json")).write_text(json.dumps(p))
        return ct.defaults(p)

    def test_load_once_and_fallback(self):
        decoder = FakeDecoder()
        warnings = []
        cache = daemon.SpriteCache(decoder, warnings.append)
        p = self.add_preset()
        first = cache.get(p, str(self.user))
        self.assertIsNotNone(first)
        self.image.unlink()
        for _ in range(5):
            self.assertIs(cache.get(p, str(self.user)), first)
        self.assertEqual(decoder.calls, 1)
        self.assertEqual(warnings, [])

        cases = {
            "missing.png": None,
            "bad.png": b"not a png",
            "decode.png": png(broken=True),
            "wide.png": png(width=513, height=1),
            "tall.png": png(width=1, height=513),
            "large.png": b"x" * (ct.MAX_SPRITE_BYTES + 1),
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                if content is not None:
                    (self.user / name).write_bytes(content)
                cache.clear()
                p = self.add_preset(sprite=name)
                before = len(warnings)
                self.assertIsNone(cache.get(p, str(self.user)))
                self.assertIsNone(cache.get(p, str(self.user)))
                self.assertEqual(len(warnings), before + 1)
                self.assertIn("using dots", warnings[-1])
                if name == "decode.png":
                    # Structural validation succeeds; decoding detects this damage.
                    ct.load_file(self.user / "mine.json")
                else:
                    with self.assertRaises(ct.TrailError):
                        ct.load_file(self.user / "mine.json")

        cache.clear()
        self.image.write_bytes(png(width=512, height=512))
        self.assertIsNotNone(cache.get(self.add_preset(), str(self.user)))

    def test_unsafe_sprite_paths_are_not_decoded(self):
        outside = self.base / "outside.png"
        outside.write_bytes(png())
        (self.user / "outside.png").symlink_to(outside)
        decoder = FakeDecoder()
        warnings = []
        cache = daemon.SpriteCache(decoder, warnings.append)
        for sprite in ("../outside.png", str(outside), "outside.png"):
            cache.clear()
            p = preset("particles", particles={"sprite": sprite})
            self.assertIsNone(cache.get(p, str(self.user)))
            self.add_preset(sprite=sprite)
            self.save(preset="user:mine")
            self.assertEqual(daemon.load_config(self.env)["id"], ct.DEFAULT_PRESET)
        self.assertEqual(decoder.calls, 0)
        self.assertEqual(len(warnings), 3)

    def test_selected_preset_keeps_missing_sprite_fallback(self):
        for mode in ("particles", "tether"):
            with self.subTest(mode=mode):
                self.add_preset(mode=mode, sprite="missing.png")
                self.save(preset="user:mine", overrides={"size": 9})
                config = daemon.load_config(self.env)
                self.assertEqual(config["id"], "user:mine")
                self.assertEqual(config["preset"]["mode"], mode)
                self.assertEqual(config["preset"]["size"], 9)
                self.assertEqual(config["sprite_root"], str(self.user))
                state = ct.status(self.env, runtime=False)
                self.assertEqual(state["preset"], "user:mine")
                self.assertIn("using dots", state["warnings"][0])

    def test_warning_log_waits_without_blocking(self):
        timers = []
        glib = SimpleNamespace(
            timeout_add=lambda delay, callback: timers.append(callback) or len(timers),
            source_remove=lambda ident: None)
        dg = SimpleNamespace(Gtk=None, Gdk=None, GLib=glib,
                             palette=lambda path: {"primary": "#112233"})
        view = daemon.OverlayView(dg, None, FakeDecoder(), self.env)
        locations = ct.paths(self.env)
        with ct._write_lock(locations):
            view._warn("particles.sprite missing.png: missing; using dots")
            view._warn("second warning")
            self.assertEqual(len(view.pending_warnings), 2)
        timers[-1]()
        self.assertEqual(view.pending_warnings, [])
        entries = ct._log_entries(locations["log"])
        self.assertEqual([entry["action"] for entry in entries], ["warning", "warning"])
        self.assertIn("using dots", entries[0]["detail"])


class ModeControllerTest(overlay.Base):
    def test_modes_fade_and_use_shared_gating(self):
        class View(overlay.FakeView):
            def draw(self, items, preset, monitors, cursor=None):
                self.cursor = cursor
                super().draw(items, preset, monitors)

        for mode in ("particles", "ribbon", "tether"):
            with self.subTest(mode=mode):
                self.view = View()
                self.ipc.clients = []
                self.ipc.active = {}
                self.battery = True
                c = self.controller(preset="builtin:" + mode, fps=60)
                self.assertEqual(c.reason, "idle")
                self.assertAlmostEqual(self.advance(c, 0.1, dx=120), 1 / 20)
                self.assertEqual(c.simulation["mode"], mode)
                self.assertTrue(self.view.visible)
                if mode == "tether":
                    self.assertEqual(self.view.cursor, self.ipc.point)
                frames = len(self.view.frames)
                self.now += 0.001
                c.tick()
                self.assertEqual(len(self.view.frames), frames)
                for _ in range(50):
                    if c.reason == "idle":
                        break
                    self.advance(c)
                self.assertEqual(c.reason, "idle")
                self.assertFalse(self.view.visible)

                self.advance(c, 0.25, dx=60)
                self.ipc.active = overlay.client(0, fullscreen=2)
                c.refresh()
                self.assertEqual(c.reason, "fullscreen")
                self.assertFalse(self.view.visible)
                self.assertIsNone(c.next_delay())
                self.ipc.active = {}
                c.refresh()
                self.assertEqual(c.simulation["items"], [])

                self.ipc.active = overlay.client(0, tags=["game"])
                c.refresh()
                self.assertEqual(c.reason, "game")
                self.ipc.active = {}
                c.refresh()
                c.guard.paused = True
                self.advance(c, 0.25, dx=60)
                self.assertEqual(c.reason, "cpu-limit")
                self.reduce(True)
                self.assertIsNone(c.reload())
                self.assertEqual(c.reason, "reduced-effects")
                self.reduce(False)


class RenderTest(overlay.Base):
    @classmethod
    def setUpClass(cls):
        try:
            import cairo
            import demiarch_gtk as dg
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK3 or Cairo is unavailable: {error}")
        initialized = dg.Gtk.init_check()
        if isinstance(initialized, tuple):
            initialized = initialized[0]
        if not initialized:
            raise unittest.SkipTest("no display is available")
        cls.dg, cls.cairo = dg, cairo

    def setUp(self):
        super().setUp()
        self.user = Path(ct.paths(self.env)["user"])
        self.user.mkdir(parents=True)
        self.view = daemon.OverlayView(self.dg, overlay.FakeLayer(), self.cairo, self.env)
        self.addCleanup(self.view.monitors_changed)

    def pixel(self, surface, x, y):
        surface.flush()
        data = surface.get_data()
        offset = int(y) * surface.get_stride() + int(x) * 4
        value = int.from_bytes(bytes(data[offset:offset + 4]), sys.byteorder)
        return ((value >> 16) & 255, (value >> 8) & 255, value & 255, (value >> 24) & 255)

    def render(self, p, positions=None):
        positions = positions or [[-80, 80], [-40, 80], [0, 80], [40, 60], [80, 60]]
        self.ipc.monitors = [
            overlay.monitor(0, "TEST-1", -300, 0, 300, 200),
            overlay.monitor(1, "TEST-2", 0, 0, 300, 200),
        ]
        (self.user / "render.json").write_text(json.dumps(p))
        self.save(preset="user:render")
        c = daemon.Controller(self.ipc, self.view, environ=self.env,
                              clock=lambda: self.now, cpu=lambda: self.cpu,
                              battery=lambda: self.battery, rect_of=overlay.logical_rect)
        self.ipc.point = list(positions[0])
        c.reload()
        for point in positions[1:]:
            self.now += 0.1
            self.ipc.point = list(point)
            c.tick()
        return c, self.surfaces()

    def surfaces(self):
        result = {}
        for ident, record in self.view.windows.items():
            if not record["window"].get_visible():
                continue
            # Render at the monitor's logical position into an offscreen surface.
            surface = self.cairo.ImageSurface(self.cairo.FORMAT_ARGB32, 300, 200)
            self.view._draw(record, record["window"], self.cairo.Context(surface))
            result[ident] = surface
        return result

    def test_ribbon_render(self):
        p = ct.load_file(os.path.join(ct.BUILTIN_DIR, "ribbon.json"))
        p.update(colors=["#FF0000"], opacity=1)
        p["ribbon"] = {"length": 300, "start_width": 16, "taper": 1}
        c, surfaces = self.render(p, [[-100, 80], [100, 80]])
        self.assertEqual(set(surfaces), {0, 1})
        head = self.pixel(surfaces[1], 98, 80)
        middle = self.pixel(surfaces[1], 10, 80)
        tail = self.pixel(surfaces[0], 210, 80)
        self.assertGreater(head[3], middle[3])
        self.assertGreater(middle[3], tail[3])
        self.assertGreater(tail[3], 0)
        self.assertGreater(self.pixel(surfaces[1], 90, 85)[3], 0)
        self.assertEqual(self.pixel(surfaces[0], 215, 85)[3], 0)

        for record in self.view.windows.values():
            self.assertFalse(record["window"].get_accept_focus())
            self.assertTrue(record["window"].get_window().get_pass_through())
        self.now += p["lifetime_ms"] / 1000 + 0.001
        c.tick()
        self.assertEqual(self.surfaces(), {})
        self.assertFalse(self.view.geometry)

    def test_tether_render(self):
        p = preset("tether", size=8, opacity=1, lifetime_ms=1000,
                   tether={"points": 1, "length": 200, "slack": 1, "bounce": 0})
        c, surfaces = self.render(p, [[-80, 80], [80, 80]])
        self.assertEqual(set(surfaces), {0, 1})
        self.assertGreater(self.pixel(surfaces[0], 250, 80)[3], 0)
        self.assertGreater(self.pixel(surfaces[1], 40, 80)[3], 0)
        before = self.pixel(surfaces[1], 40, 80)[3]
        self.now += 0.25
        c.tick()
        after = self.surfaces()
        self.assertTrue(after)
        maximum = max(max(bytes(surface.get_data())) for surface in after.values())
        self.assertLess(maximum, 255)
        self.assertGreater(before, 0)
        self.now += 1
        c.tick()
        self.assertEqual(self.surfaces(), {})

    def test_particle_and_png_render(self):
        (self.user / "image.png").write_bytes(png(width=8, height=4))
        for use_png in (False, True):
            with self.subTest(png=use_png):
                options = {"shape": "star", "density": 100, "drift": [0, 0], "gravity": 0}
                if use_png:
                    options["sprite"] = "image.png"
                p = preset("particles", size=12 if use_png else 8, opacity=1,
                           particles=options)
                c, surfaces = self.render(p, [[-60, 80], [60, 80]])
                self.assertEqual(set(surfaces), {0, 1})
                item = next(item for item in c.simulation["items"]
                            if 10 < item["x"] < 290)
                x, y = round(item["x"]), round(item["y"])
                color = self.pixel(surfaces[1], x, y)
                self.assertGreater(color[3], 0)
                if use_png:
                    self.assertGreater(color[1], color[0] + color[2])
                    loaded = self.view.sprites.surface
                    self.surfaces()
                    self.assertIs(self.view.sprites.surface, loaded)
                else:
                    self.assertGreater(color[0], color[1] + color[2])

    def test_tether_png_and_missing_sprite_render(self):
        (self.user / "image.png").write_bytes(png())
        p = preset("tether", size=12, opacity=1,
                   tether={"points": 2, "length": 200, "slack": 1, "sprite": "image.png"})
        c, surfaces = self.render(p, [[-60, 80], [60, 80]])
        item = c.simulation["items"][-1]
        ident = 0 if item["x"] < 0 else 1
        x = item["x"] + (300 if ident == 0 else 0)
        color = self.pixel(surfaces[ident], round(x), round(item["y"]))
        self.assertGreater(color[1], color[0])

        p = preset("particles", size=12, opacity=1,
                   particles={"shape": "star", "density": 100, "drift": [0, 0],
                              "gravity": 0, "sprite": "missing.png"})
        c, surfaces = self.render(p, [[-60, 80], [60, 80]])
        item = next(item for item in c.simulation["items"] if 10 < item["x"] < 50)
        color = self.pixel(surfaces[1], round(item["x"]), round(item["y"]))
        self.assertGreater(color[0], color[1])
        self.surfaces()
        entries = ct._log_entries(ct.paths(self.env)["log"])
        warnings = [entry for entry in entries if entry["action"] == "warning"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("missing.png", warnings[0]["detail"])

    def test_line_crossing_monitor_without_endpoints(self):
        p = preset("ribbon", opacity=1,
                   ribbon={"length": 500, "start_width": 10, "taper": 0})
        state = ct.simulate(p, [[-100, 80], [150, 80]], 33)
        monitors = [
            overlay.monitor(0, "LEFT", -100, 0, 80, 200),
            overlay.monitor(1, "MIDDLE", -20, 0, 40, 200),
            overlay.monitor(2, "RIGHT", 20, 0, 200, 200),
        ]
        self.view.draw(state["items"], p, monitors)
        self.assertEqual(set(self.view.windows), {0, 1, 2})
        surface = self.cairo.ImageSurface(self.cairo.FORMAT_ARGB32, 40, 200)
        record = self.view.windows[1]
        self.view._draw(record, record["window"], self.cairo.Context(surface))
        self.assertGreater(self.pixel(surface, 20, 80)[3], 0)

    def test_sprite_changes_reload_in_service(self):
        image = self.user / "image.png"
        image.write_bytes(png())
        p = preset("particles", particles={"sprite": "image.png"})
        (self.user / "render.json").write_text(json.dumps(p))
        self.save(preset="user:render")
        service = daemon.Service(self.dg, self.ipc, self.view, self.env)
        # Exercise file watching without requiring real compositor sockets.
        locations = ct.paths(self.env)
        service.watch_targets = [(locations["user"], True)]
        service.watcher = daemon.FileWatcher(
            self.dg.Gio, self.dg.GLib, service.watch_targets, service.settings_changed)

        def cleanup():
            service.watcher.close()
            if service.timer:
                self.dg.GLib.source_remove(service.timer)
                service.timer = 0

        self.addCleanup(cleanup)
        service.controller.reload()
        service._watch_sprite()
        first = self.view.sprites.surface
        self.assertIsNotNone(first)
        replacement = self.user / ".replacement"
        replacement.write_bytes(b"bad image")
        os.replace(replacement, image)
        service._reload_changed()
        self.assertIsNone(self.view.sprites.surface)
        image.write_bytes(png(color=(0, 0, 255, 255)))
        service._reload_changed()
        self.assertIsNotNone(self.view.sprites.surface)
        self.assertIsNot(self.view.sprites.surface, first)


if __name__ == "__main__":
    if os.environ.get("CURSOR_TRAILS_TEST_XVFB") != "1" and shutil.which("xvfb-run"):
        env = dict(os.environ, CURSOR_TRAILS_TEST_XVFB="1", GDK_BACKEND="x11",
                   NO_AT_BRIDGE="1")
        os.execvpe("xvfb-run", ["xvfb-run", "-a", "-s", "-screen 0 1280x1024x24",
                               sys.executable, "-B", os.path.abspath(__file__), *sys.argv[1:]], env)
    unittest.main(verbosity=1)
