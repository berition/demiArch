#!/usr/bin/env python3
"""Login screen preview renderer and PNG command (demiArch #688).

  python3 core/tests/test-ly-preview-688.py
"""
import hashlib
import importlib.util
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")
sys.dont_write_bytecode = True
sys.path.insert(0, HYPR)

try:
    import cairo
except ImportError:
    print("  SKIP  ly preview (pycairo is not installed)", flush=True)
    sys.exit(0)

import ly_preview as lp

spec = importlib.util.spec_from_file_location("ly_settings_688", os.path.join(HYPR, "ly-settings.py"))
ls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ls)

ANIMATIONS = ("none", "doom", "matrix", "colormix", "gameoflife", "dur_file")


def preset(name):
    settings = ls.load_defaults()
    settings.update(ls.PRESETS[name])
    return settings


def advance(preview, n):
    for _ in range(n):
        preview.step()
    return preview


def pixels(surface):
    surface.flush()
    return bytes(surface.get_data())


def digest(surface):
    return hashlib.sha256(pixels(surface)).hexdigest()


def pixel(surface, x, y):
    data = pixels(surface)
    i = y * surface.get_stride() + x * 4
    value = int.from_bytes(data[i:i + 4], sys.byteorder)
    return value & 0xFFFFFF


class LyPreviewTest(unittest.TestCase):
    def test_every_animation_at_frames_0_and_30(self):
        self.assertEqual(set(ANIMATIONS), set(ls.ANIMATIONS))
        for animation in ANIMATIONS:
            with self.subTest(animation=animation):
                p = lp.LyPreview({"animation": animation}, cols=60, rows=20)
                first = p.surface(600, 360)
                self.assertEqual((first.get_width(), first.get_height()), (600, 360))
                advance(p, 30)
                self.assertEqual(p.frame, 30)
                last = p.surface(600, 360)
                self.assertEqual((last.get_width(), last.get_height()), (600, 360))
                self.assertEqual(len(pixels(last)), last.get_stride() * 360)

    def test_matrix_frame_0_has_rain(self):
        p = lp.LyPreview({"animation": "matrix"}, cols=120, rows=34)
        self.assertEqual(p.frame, 0)
        non_blank = [(i % p.cols, i // p.cols, cell)
                     for i, cell in enumerate(p.background)
                     if cell is not None and cell[0] != " "]
        self.assertGreater(len(non_blank), 80, "matrix should show rain immediately at frame 0")
        rows_hit = {y for _, y, _ in non_blank}
        self.assertGreater(len(rows_hit), 10, "matrix rain should span many rows at frame 0")

    def test_doom_frame_0_reaches_steady_state_height(self):
        p = lp.LyPreview({"animation": "doom"}, cols=240, rows=67)
        self.assertEqual(p.frame, 0)
        non_blank_rows = [i // p.cols for i, cell in enumerate(p.background)
                          if cell is not None and cell[0] != " "]
        self.assertTrue(non_blank_rows, "doom should show fire at frame 0")
        fire_height_rows = p.rows - min(non_blank_rows)
        self.assertGreaterEqual(fire_height_rows, 25,
                                f"doom fire at frame 0 too short: {fire_height_rows} rows")

    def test_same_seed_gives_same_pixels(self):
        for animation in ("doom", "matrix", "colormix", "gameoflife"):
            with self.subTest(animation=animation):
                n = 300 if animation == "matrix" else 30
                hashes = []
                for seed in (7, 7, 8):
                    p = lp.LyPreview({"animation": animation}, cols=60, rows=20, seed=seed)
                    hashes.append(digest(advance(p, n).surface(600, 360)))
                    self.assertEqual(hashes[-1], digest(p.surface(600, 360)))
                self.assertEqual(hashes[0], hashes[1])
                self.assertNotEqual(hashes[0], hashes[2])

    def test_solid_purple_background(self):
        p = lp.LyPreview(preset("solid-purple"))
        surf = p.surface()
        # Without demiArch's start_cmd, ly clears the screen to the terminal default, and
        # the Linux console maps the dark bg 0x002a1d55 to black.
        self.assertEqual(pixel(surf, 2, 3 * p.cell_height + 2), 0x000000)
        bx, by, bw, bh = p.regions()["box"]
        self.assertEqual(pixel(surf, bx + bw // 2, by + bh - 2), 0x000000)

    def test_default_preview_is_calm_purple(self):
        default = os.path.join(CORE, "packages", "ly", "config.ini")
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "preview.png")
            cfg_path = os.path.join(tmp, "config.ini")
            shutil.copy(default, cfg_path)
            env = dict(os.environ)
            cmd = ["bash", os.path.join(HYPR, "ly-settings.sh"), "preview", "--png", out,
                   "--config", cfg_path, "--cells", "120x34", "--size", "960x544"]
            res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(res.returncode, 0, res.stderr)
            surf = cairo.ImageSurface.create_from_png(out)
            self.assertEqual(pixel(surf, 2, 50), 0x2A1D55)
            self.assertEqual(pixel(surf, 940, 500), 0x2A1D55)

            with open(cfg_path, encoding="utf-8") as fh:
                text = fh.read()
            settings = ls.parse_values(text.splitlines(keepends=True))
            self.assertEqual(settings["animation"], "none")
            p = lp.LyPreview(settings)
            surf = p.surface()
            bx, by, bw, bh = p.regions()["box"]
            self.assertEqual(pixel(surf, bx + bw // 2, by + bh - 2), 0x2A1D55)

            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write(text.replace("bg = 0x002a1d55", "bg = 0x00102030"))
            res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(res.returncode, 0, res.stderr)
            surf = cairo.ImageSurface.create_from_png(out)
            self.assertEqual(pixel(surf, 2, 50), 0x102030)

            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write(text.replace("start_cmd = /etc/ly/demiarch-startup.sh",
                                      "start_cmd = /etc/ly/startup.sh"))
            res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(res.returncode, 0, res.stderr)
            surf = cairo.ImageSurface.create_from_png(out)
            self.assertEqual(pixel(surf, 2, 50), 0x000000)

            animated = dict(settings)
            animated["animation"] = "colormix"
            self.assertIsNone(lp.LyPreview(animated, cols=60, rows=20).palette_override)

    def test_linux_vt_palette_mapping(self):
        self.assertEqual(lp.rgb_of(0x00141218, foreground=False), (0x00, 0x00, 0x00))
        self.assertEqual(lp.rgb_of(0x00141218, foreground=True), (0x55, 0x55, 0x55))
        self.assertEqual(lp.rgb_of(0x003A2380, foreground=False), (0x00, 0x00, 0xAA))
        self.assertEqual(lp.rgb_of(0x003A2380, foreground=True), (0x00, 0x00, 0xAA))
        self.assertEqual(lp.rgb_of(0x00523886, foreground=True), (0xAA, 0x00, 0xAA))
        self.assertEqual(lp.rgb_of(0x00764A9E, foreground=True), (0xAA, 0x00, 0xAA))
        self.assertEqual(lp.rgb_of(0x0000FF00, foreground=True), (0x55, 0xFF, 0x55))

    def test_clock_null_hides_clock_and_outline(self):
        cfg = preset("solid-purple")
        cfg["clock"] = "null"
        p = lp.LyPreview(cfg, cols=lp.PREVIEW_COLS, rows=lp.PREVIEW_ROWS)
        base = digest(p.surface(600, 300))
        self.assertEqual(p._small_clock_parts, [])
        self.assertEqual(base, digest(p.surface(600, 300, highlight="small_clock")))
        cfg["bigclock"] = "none"
        p2 = lp.LyPreview(cfg, cols=lp.PREVIEW_COLS, rows=lp.PREVIEW_ROWS)
        base2 = digest(p2.surface(600, 300))
        self.assertEqual(p2._clock_parts, [])
        self.assertEqual(base2, digest(p2.surface(600, 300, highlight="clock")))

    def test_colormix_cells(self):
        # 60x20 grid, both phase offsets 0. Length * 5 from the colormix formula:
        # (30, 10), frame 1: 3.098 -> 3; (0, 0), frame 1: 8.048 -> 8;
        # (45, 15), frame 11: 10.948 -> 10.
        red, green, blue = 0x00FF0000, 0x0000FF00, 0x000000FF
        cases = [
            (30, 10, 1, 3, ("░", red, green)),
            (0, 0, 1, 8, ("█", blue, red)),
            (45, 15, 11, 10, ("▒", blue, red)),
        ]
        p = lp.LyPreview({"animation": "colormix", "colormix_col1": red,
                          "colormix_col2": green, "colormix_col3": blue}, cols=60, rows=20)
        p.pattern_cos_mod = p.pattern_sin_mod = 0.0
        p.mix_frames = 0
        for frame in range(1, 12):
            p._colormix()
            for x, y, f, index, cell in cases:
                if f == frame:
                    with self.subTest(x=x, y=y, frame=frame):
                        self.assertEqual(lp.colormix_index(x, y, 60, 20, frame, 0.0, 0.0), index)
                        self.assertEqual(p.background[y * 60 + x], cell)

    def test_highlight_only_changes_its_region(self):
        p = advance(lp.LyPreview(preset("solid-purple")), 1)
        width, height = 500, 330
        base_surface = p.surface(width, height)
        base = pixels(base_surface)
        stride = base_surface.get_stride()
        regions = p.regions(width, height)
        self.assertEqual(set(regions), set(lp.REGIONS))
        for name, (x, y, w, h) in regions.items():
            with self.subTest(region=name):
                marked = pixels(p.surface(width, height, highlight=name))
                self.assertNotEqual(hashlib.sha256(base).digest(),
                                    hashlib.sha256(marked).digest())
                full = name in ("background", "animation")
                # Full-screen regions use an inset outline. Other regions are outlined just
                # outside them, no more than 2 px away.
                margin = 0 if full else 2
                for row in range(height):
                    start = row * stride
                    end = start + width * 4
                    if base[start:end] == marked[start:end]:
                        continue
                    self.assertTrue(y - margin <= row < y + h + margin, f"{name} changed row {row}")
                    left = start + max(0, x - margin) * 4
                    right = start + min(width, x + w + margin) * 4
                    self.assertTrue(base[start:left] == marked[start:left])
                    self.assertTrue(base[right:end] == marked[right:end])

                # Highlights are outlines: the interior keeps the original colours.
                if full:
                    band = 8
                    for row in range(y + band, y + h - band):
                        left = row * stride + (x + band) * 4
                        right = row * stride + (x + w - band) * 4
                        self.assertTrue(base[left:right] == marked[left:right],
                                        f"{name} tinted interior row {row}")
                elif name not in ("clock", "small_clock"):
                    for row in range(max(y, margin), min(y + h, height - margin)):
                        left = row * stride + max(x, margin) * 4
                        right = row * stride + min(x + w, width - margin) * 4
                        self.assertTrue(base[left:right] == marked[left:right],
                                        f"{name} tinted interior row {row}")

                if name in ("clock", "small_clock"):
                    raw_parts = p._small_clock_parts if name == "small_clock" else p._clock_parts
                    parts = [p._pixel_rect(r, width, height) for r in raw_parts]
                    for ox, oy, ow, oh in parts:
                        for row in range(max(oy, 2), min(oy + oh, height - 2)):
                            for col in range(max(ox, 2), min(ox + ow, width - 2)):
                                i = row * stride + col * 4
                                if base[i:i + 4] == marked[i:i + 4]:
                                    continue
                                self.assertTrue(any(
                                    qx - 2 <= col < qx + qw + 2 and qy - 2 <= row < qy + qh + 2
                                    and not (qx <= col < qx + qw and qy <= row < qy + qh)
                                    for qx, qy, qw, qh in parts))

                if name == "background":
                    # The outline is inset from the preview edge and is dashed.
                    for edge in (0, 1, 2, 3):
                        for row in (y + edge, y + h - 1 - edge):
                            left = row * stride + x * 4
                            right = left + w * 4
                            self.assertTrue(base[left:right] == marked[left:right])
                    top = y + 4
                    row_pixels = [
                        marked[top * stride + col * 4:top * stride + col * 4 + 4]
                        != base[top * stride + col * 4:top * stride + col * 4 + 4]
                        for col in range(x + 4, x + w - 4)
                    ]
                    self.assertIn(True, row_pixels)
                    self.assertIn(False, row_pixels)

    def test_dur_file_draws_still_frame_note(self):
        p = lp.LyPreview({"animation": "dur_file"})
        note = "dur_file plays an animation file; preview shows a still frame"
        grid = p.cells()
        row = next(i for i, cells in enumerate(grid)
                   if note in "".join(c[0] for c in cells))
        first = p.surface()
        advance(p, 30)
        self.assertEqual(digest(first), digest(p.surface()))

        # The same screen without the note must differ where the note is drawn.
        none = lp.LyPreview({"animation": "none"})
        self.assertNotIn(note, none.text())
        col = "".join(c[0] for c in grid[row]).index(note)
        x, y, w, h = p._pixel_rect((col, row, len(note), 1), *p.natural_size)
        other = none.surface()
        a, b = pixels(first), pixels(other)
        stride = first.get_stride()
        self.assertTrue(any(a[r * stride + x * 4:r * stride + (x + w) * 4] !=
                            b[r * stride + x * 4:r * stride + (x + w) * 4]
                            for r in range(y, y + h)))

    def test_cli_writes_png_of_requested_size(self):
        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            with open(config, "rb") as fh:
                before = fh.read()
            out = os.path.join(tmp, "preview.png")
            env = dict(os.environ, HOME=tmp, LY_CONFIG=os.path.join(tmp, "absent.ini"),
                       PYTHONDONTWRITEBYTECODE="1")
            res = subprocess.run(
                ["bash", os.path.join(HYPR, "ly-settings.sh"), "preview", "--png", out,
                 "--frame", "2", "--config", config, "--size", "640x400", "--highlight", "box"],
                capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout, f"wrote {out} (640x400, frame 2)\n")
            with open(out, "rb") as fh:
                data = fh.read()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", data[16:24]), (640, 400))
            with open(config, "rb") as fh:
                self.assertEqual(before, fh.read())
            self.assertEqual(sorted(os.listdir(tmp)), ["config.ini", "preview.png"])

    def test_default_grid_is_a_1920x1080_console(self):
        settings = preset("none")
        settings["box_title"] = "demiArch"  # from core/packages/ly/config.ini
        p = lp.LyPreview(settings)
        self.assertEqual((p.cols, p.rows), (240, 67))
        self.assertEqual((p.cell_width, p.cell_height), (8, 16))
        self.assertEqual(p.natural_size, (1920, 1072))
        self.assertEqual(lp.cells_for_resolution(1920, 1080), (240, 67))
        lines = p.text().splitlines()
        self.assertIn("F6 increase brightness", lines[0])
        self.assertTrue(lines[0].endswith("Fri 02 Jan 12:34"), lines[0])
        hints_end = lines[0].index("brightness") + len("brightness")
        self.assertGreater(lines[0].rindex("Fri 02 Jan"), hints_end + 1)
        # The box title starts right after the top-left corner, as in ly 1.4.1.
        title_row = next(line for line in lines if "┌" in line)
        self.assertEqual(title_row[title_row.index("┌") + 1:][:8], "demiArch")
        # The first row inside the box is the info line, which shows the host name.
        info_row = next(line for line in lines if "<" in line and "demiArch" in line
                        and "wayland" not in line)
        self.assertRegex(info_row.strip(), r"^│\s+<\s+demiArch\s+>\s+│$")

    def test_output_size_does_not_depend_on_the_system_font(self):
        p = lp.LyPreview(preset("none"))
        before = digest(p.surface(960, 536))
        p.font_scale *= 1.5  # as if another monospace font were twice as wide per point
        self.assertEqual(p.natural_size, (1920, 1072))
        p.font_scale /= 1.5
        self.assertEqual(before, digest(p.surface(960, 536)))

    def test_cli_cells_option(self):
        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            env = dict(os.environ, HOME=tmp, PYTHONDONTWRITEBYTECODE="1")
            cli = os.path.join(HYPR, "ly-settings.sh")
            out = os.path.join(tmp, "small.png")
            res = subprocess.run(["bash", cli, "preview", "--png", out, "--config", config,
                                  "--cells", "100x30", "--size", "800x480"],
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(out, "rb") as fh:
                self.assertEqual(struct.unpack(">II", fh.read(24)[16:24]), (800, 480))
            bad = subprocess.run(["bash", cli, "preview", "--png", out, "--config", config,
                                  "--cells", "10x10"],
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("--cells must be COLSxROWS", bad.stderr)


class LyPreviewWidgetTest(unittest.TestCase):
    """The GTK3 preview widget, headless under Xvfb (GDK_BACKEND=x11)."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("GDK_BACKEND", "x11")
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk
        except (ImportError, ValueError):
            raise unittest.SkipTest("GTK3 is not available")
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("no display")
        cls.Gtk = Gtk
        cls.widget_class = lp.LyPreviewWidget

    def setUp(self):
        self.win = self.Gtk.Window()
        self.win.set_default_size(640, 400)
        self.preview = self.widget_class({"animation": "colormix",
                                          "animation_frame_delay": "60"})
        self.win.add(self.preview)
        self.win.show_all()
        self.win.present()
        self.pump(0.6)

    def tearDown(self):
        self.win.destroy()
        self.pump(0.1)

    def pump(self, seconds=0.2):
        end = time.time() + seconds
        while time.time() < end:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def test_set_settings_redraws_without_writing(self):
        self.assertTrue(self.preview.timer_running)
        before = self.preview.draws
        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            self.preview.set_settings({"animation": "none", "bg": "0x003A2380"})
            self.pump(0.3)
            self.assertEqual(os.listdir(tmp), [])
        self.assertGreater(self.preview.draws, before)
        self.assertEqual(self.preview.preview.animation, "none")
        self.assertEqual(self.preview.preview.bg, 0x003A2380)
        self.assertFalse(self.preview.timer_running)

    def test_timer_stops_when_hidden_or_unmapped_and_restarts(self):
        self.assertTrue(self.preview.timer_running)
        frame = self.preview.preview.frame
        self.pump(0.5)
        self.assertGreater(self.preview.preview.frame, frame)
        self.preview.hide()
        self.pump(0.1)
        self.assertFalse(self.preview.timer_running)
        self.preview.show()
        self.pump(0.3)
        self.assertTrue(self.preview.timer_running)
        self.win.hide()
        self.pump(0.1)
        self.assertFalse(self.preview.get_mapped())
        self.assertFalse(self.preview.timer_running)
        stopped = self.preview.preview.frame
        self.pump(0.4)
        self.assertEqual(self.preview.preview.frame, stopped)
        self.win.show_all()
        self.win.present()
        self.pump(0.3)
        self.assertTrue(self.preview.timer_running)

    def test_timer_stops_when_window_is_inactive(self):
        self.assertTrue(self.preview.timer_running)
        other = self.Gtk.Window()
        other.show_all()
        other.present()
        self.pump(0.4)
        if self.win.is_active():
            other.destroy()
            self.skipTest("the display does not change window focus")
        self.assertFalse(self.preview.timer_running)
        self.win.present()
        self.pump(0.4)
        self.assertTrue(self.win.is_active())
        self.assertTrue(self.preview.timer_running)
        other.destroy()
        self.pump(0.1)

    def test_frame_delay_is_clamped(self):
        self.preview.set_settings({"animation": "colormix", "animation_frame_delay": "1"})
        self.assertEqual(self.preview.frame_delay_ms(), lp.MIN_FRAME_DELAY_MS)
        self.preview.set_settings({"animation": "colormix", "animation_frame_delay": "60000"})
        self.assertEqual(self.preview.frame_delay_ms(), lp.MAX_FRAME_DELAY_MS)

    def test_hover_and_flash_regions(self):
        self.preview.set_hover("border")
        self.assertEqual(self.preview._hover, "border")
        self.preview.set_hover(None)
        self.assertIsNone(self.preview._hover)
        self.preview.flash("box")
        self.assertEqual(self.preview._flash_region, "box")
        self.pump(1.5)
        self.assertIsNone(self.preview._flash_region)

    def test_destroy_disconnects_window_and_stops_timers(self):
        win = self.preview._window
        handler = self.preview._active_handler
        self.assertIsNotNone(win)
        self.assertIsNotNone(handler)
        self.assertTrue(win.handler_is_connected(handler))
        self.preview.flash("box")
        self.preview.destroy()
        self.pump(0.1)
        self.assertTrue(self.preview._destroyed)
        self.assertFalse(self.preview.timer_running)
        self.assertIsNone(self.preview._flash_timer)
        self.assertFalse(win.handler_is_connected(handler))

    def test_guarded_lifecycle_before_realize_and_on_unrealize(self):
        widget = lp.LyPreviewWidget({"animation": "colormix", "animation_frame_delay": "16"})
        self.assertFalse(widget._has_drawn)
        self.assertFalse(widget.animation_should_run())
        self.assertFalse(widget.timer_running)
        widget.set_hover("animation")
        widget.flash("box")
        self.assertIsNone(widget._flash_timer)
        self.assertFalse(widget._on_draw(widget, None))
        self.assertEqual(widget.draws, 0)
        self.assertFalse(widget._on_tick())
        self.assertFalse(widget._on_flash_tick())

        self.win.hide()
        self.pump(0.05)
        win = self.Gtk.Window()
        win.set_default_size(400, 260)
        win.add(widget)
        win.show_all()
        win.present()
        self.pump(0.3)
        try:
            self.assertTrue(widget._has_drawn)
            self.assertGreater(widget.draws, 0)
            self.assertTrue(widget.timer_running)
            widget.flash("box")
            self.assertIsNotNone(widget._flash_timer)
            widget._on_unrealize()
            self.assertFalse(widget._has_drawn)
            self.assertFalse(widget.timer_running)
            self.assertIsNone(widget._flash_timer)
        finally:
            win.destroy()
            self.pump(0.1)


class LySettingsPreviewTest(unittest.TestCase):
    """The preview in the Login Screen settings, standalone and embedded."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("GDK_BACKEND", "x11")
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gdk, GLib, Gtk
        except (ImportError, ValueError):
            raise unittest.SkipTest("GTK3 is not available")
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("no display")
        cls.Gtk, cls.Gdk, cls.GLib = Gtk, Gdk, GLib
        import demiarch_gtk as dg
        dg.init()
        cls.dg = dg

    def pump(self, seconds=0.2):
        end = time.time() + seconds
        while time.time() < end:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def check_page(self, app):
        preview = app.preview
        self.assertIsNotNone(preview)
        content = app.win.content
        self.assertIs(content.get_children()[0].get_children()[0], preview)
        rows = {key: region for _row, key, region in app.preview_rows}
        for key in ("animation", "bg", "border_fg", "hide_borders", "clock", "numlock",
                    "default_input", "bigclock"):
            self.assertEqual(rows.get(key), lp.KEY_REGION[key], key)
        switch = app.switches["hide_borders"]
        top = app.win.get_toplevel()
        if isinstance(top, self.Gtk.Window):
            top.set_focus(switch)
            self.pump(0.05)
            self.assertEqual(preview._hover, "border")
            top.set_focus(None)
            self.pump(0.05)
            self.assertIsNone(preview._hover)
        else:
            app.on_preview_focus(app.preview_pointer_window, switch)
            self.assertEqual(preview._hover, "border")
            app.on_preview_focus(app.preview_pointer_window, None)
            self.assertIsNone(preview._hover)
        before = dict(current_settings(app.path))
        switch = app.switches["hide_key_hints"]
        flashes = []
        original_flash = preview.flash

        def record_flash(region):
            original_flash(region)
            flashes.append(preview._flash_region)

        preview.flash = record_flash
        try:
            switch.set_active(not switch.get_active())
            self.pump(0.3)
        finally:
            preview.flash = original_flash
        self.assertIn("hints", flashes)

    def test_standalone_window(self):
        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            app = ls.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, config)
            app.win.show_all()
            app.auth.hide()
            self.pump(0.4)
            try:
                self.check_page(app)
            finally:
                app.on_destroy()
                app.win.destroy()
                self.pump(0.1)

    def test_invalid_typing_keeps_last_valid_preview_value(self):
        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            app = ls.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, config)
            app.win.show_all()
            app.auth.hide()
            self.pump(0.3)
            try:
                entry, btn = app.colors["border_fg"]
                entry.set_text("#ff0000")
                self.pump(0.1)
                self.assertEqual(app.preview.preview.colors["border_fg"], 0x00FF0000)
                rgba = btn.get_rgba()
                self.assertEqual((round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255)),
                                 (255, 0, 0))
                entry.set_text("#12")
                self.pump(0.1)
                self.assertEqual(app.preview.preview.colors["border_fg"], 0x00FF0000)
                rgba2 = btn.get_rgba()
                self.assertEqual((round(rgba2.red * 255), round(rgba2.green * 255), round(rgba2.blue * 255)),
                                 (255, 0, 0))
            finally:
                app.on_destroy()
                app.win.destroy()
                self.pump(0.1)

    def test_combo_tab_focus_highlights_preview(self):
        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            app = ls.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, config)
            app.win.show_all()
            app.auth.hide()
            self.pump(0.3)
            try:
                # Real Tab from "No animation" preset button onto Animation ComboBoxText
                # must leave the preview highlighted on "animation" (never cleared by focus-out).
                app.preset_buttons["none"].grab_focus()
                self.pump(0.05)
                self.assertEqual(app.preview._hover, "animation")
                app.win.child_focus(self.Gtk.DirectionType.TAB_FORWARD)
                self.pump(0.05)
                focused = app.win.get_focus()
                self.assertIsNotNone(focused)
                self.assertTrue(focused is app.animation or focused.is_ancestor(app.animation))
                self.assertEqual(app.preview._hover, "animation")
                for combo, expected in (
                    (app.default_input, "box"),
                    (app.bigclock, "clock"),
                    (app.animation, "animation"),
                ):
                    combo.grab_focus()
                    self.pump(0.05)
                    self.assertEqual(app.preview._hover, expected)
            finally:
                app.on_destroy()
                app.win.destroy()
                self.pump(0.1)

    def test_missing_cairo_shows_one_line_note(self):
        import builtins
        real_import = builtins.__import__
        saved_lp = sys.modules.pop("ly_preview", None)

        def fail_lp(name, *args, **kwargs):
            if name in ("ly_preview", "cairo"):
                err = ImportError("No module named 'cairo'")
                err.name = "cairo"
                raise err
            return real_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            builtins.__import__ = fail_lp
            try:
                app = ls.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, config)
            finally:
                builtins.__import__ = real_import
                if saved_lp is not None:
                    sys.modules["ly_preview"] = saved_lp
            try:
                self.assertIsNone(app.preview)
                self.assertIsNotNone(app.preview_note)
                self.assertIn("python-cairo", app.preview_note.get_text())
            finally:
                app.on_destroy()
                app.win.destroy()
                self.pump(0.1)

    def test_rapid_tab_and_shift_tab_survives(self):
        """Drive the real standalone window with hundreds of fast Tab and Shift+Tab presses."""
        xdotool = shutil.which("xdotool")
        with tempfile.TemporaryDirectory(prefix="ly-preview-tab-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            # 1) Real standalone subprocess driven with XTest Tab/Shift+Tab if xdotool is available.
            if xdotool:
                proc = subprocess.Popen(
                    [sys.executable, "-X", "faulthandler",
                     os.path.join(HYPR, "ly-settings.py"), "--config", config],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                try:
                    wid = ""
                    deadline = time.time() + 5.0
                    while time.time() < deadline and not wid:
                        if proc.poll() is not None:
                            break
                        out = subprocess.run(
                            [xdotool, "search", "--onlyvisible", "--pid", str(proc.pid)],
                            capture_output=True, text=True,
                        ).stdout.strip().splitlines()
                        if out:
                            wid = out[0]
                            break
                        time.sleep(0.05)
                    self.assertIsNone(proc.poll(), "standalone window exited before Tab stress")
                    self.assertTrue(wid, "could not find visible standalone window")
                    subprocess.run([xdotool, "windowfocus", "--sync", wid],
                                   capture_output=True, text=True)
                    subprocess.run([xdotool, "key", "--delay", "1", "--repeat", "200", "Tab"],
                                   capture_output=True, text=True)
                    self.assertIsNone(proc.poll(), f"crashed during rapid Tab (rc={proc.returncode})")
                    subprocess.run([xdotool, "key", "--delay", "1", "--repeat", "200", "Shift+Tab"],
                                   capture_output=True, text=True)
                    time.sleep(0.2)
                    self.assertIsNone(proc.poll(), f"crashed during rapid Shift+Tab (rc={proc.returncode})")
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=5)
            # 2) In-process rapid focus traversal (400 Tab/Shift+Tab steps) verifying
            #    focus tracking and clean teardown without leaked handlers or idle sources.
            app = ls.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, config)
            app.win.show_all()
            app.auth.hide()
            self.pump(0.15)
            try:
                regions_seen = set()
                for i in range(400):
                    direction = (self.Gtk.DirectionType.TAB_FORWARD if i < 200
                                 else self.Gtk.DirectionType.TAB_BACKWARD)
                    app.win.child_focus(direction)
                    if app.preview._hover is not None:
                        regions_seen.add(app.preview._hover)
                    while self.Gtk.events_pending():
                        self.Gtk.main_iteration_do(False)
                self.assertGreaterEqual(len(regions_seen), 3)
            finally:
                app.on_destroy()
                app.win.destroy()
                self.pump(0.1)

    def test_paced_tab_and_shift_tab_with_redraws(self):
        """Paced Tab/Shift+Tab with redraws, animation frames, and GC must survive and highlight."""
        import gc
        xdotool = shutil.which("xdotool")
        with tempfile.TemporaryDirectory(prefix="ly-preview-paced-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            # 1) In-process paced focus moves with forced redraws and GC in both directions.
            app = ls.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, config)
            app.win.show_all()
            app.auth.hide()
            self.pump(0.15)
            try:
                draws_before = app.preview.draws
                seen_regions = set()
                saw_animation_combo = False
                for i in range(80):
                    direction = (self.Gtk.DirectionType.TAB_FORWARD if i < 40
                                 else self.Gtk.DirectionType.TAB_BACKWARD)
                    app.win.child_focus(direction)
                    focus = app.win.get_focus()
                    if focus is not None:
                        expected = app._region_for_widget(focus)
                        self.assertEqual(app.preview._hover, expected)
                        if expected is not None:
                            seen_regions.add(expected)
                        if focus is app.animation or focus.is_ancestor(app.animation):
                            saw_animation_combo = True
                            self.assertEqual(app.preview._hover, "animation")
                    app.preview.queue_draw()
                    self.pump(0.03)
                    if i % 4 == 0:
                        gc.collect()
                self.assertTrue(saw_animation_combo, "Tab traversal never landed on Animation combo")
                self.assertIn("animation", seen_regions)
                self.assertGreater(app.preview.draws, draws_before)
            finally:
                app.on_destroy()
                app.win.destroy()
                self.pump(0.1)
            # 2) Standalone subprocess with paced XTest Tab/Shift+Tab presses (40ms apart).
            if xdotool:
                proc = subprocess.Popen(
                    [sys.executable, "-X", "faulthandler",
                     os.path.join(HYPR, "ly-settings.py"), "--config", config],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                try:
                    wid = ""
                    deadline = time.time() + 5.0
                    while time.time() < deadline and not wid:
                        if proc.poll() is not None:
                            break
                        out = subprocess.run(
                            [xdotool, "search", "--onlyvisible", "--pid", str(proc.pid)],
                            capture_output=True, text=True,
                        ).stdout.strip().splitlines()
                        if out:
                            wid = out[0]
                            break
                        time.sleep(0.05)
                    self.assertIsNone(proc.poll(), "standalone window exited before paced Tab test")
                    self.assertTrue(wid, "could not find visible standalone window")
                    subprocess.run([xdotool, "windowfocus", "--sync", wid],
                                   capture_output=True, text=True)
                    subprocess.run([xdotool, "key", "--delay", "40", "--repeat", "40", "Tab"],
                                   capture_output=True, text=True)
                    self.assertIsNone(proc.poll(), f"crashed during paced Tab (rc={proc.returncode})")
                    subprocess.run([xdotool, "key", "--delay", "40", "--repeat", "40", "Shift+Tab"],
                                   capture_output=True, text=True)
                    time.sleep(0.2)
                    self.assertIsNone(proc.poll(), f"crashed during paced Shift+Tab (rc={proc.returncode})")
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=5)

    def test_fresh_launch_early_tabs_fatal_warnings(self):
        """Fresh launches with 4 early Tabs (onto Animation) survive G_DEBUG=fatal-warnings."""
        xdotool = shutil.which("xdotool")
        if not xdotool:
            self.skipTest("xdotool is not installed")
        with tempfile.TemporaryDirectory(prefix="ly-preview-early-tabs-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            cfg_home = os.path.join(tmp, "xdg-cfg")
            os.makedirs(cfg_home, exist_ok=True)
            env = dict(os.environ)
            env["G_DEBUG"] = "fatal-warnings"
            env["NO_AT_BRIDGE"] = "1"
            env["XDG_CONFIG_HOME"] = cfg_home
            script = os.path.join(HYPR, "ly-settings.py")
            for run in range(5):
                proc = subprocess.Popen(
                    [sys.executable, script, "--config", config],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                try:
                    wid = ""
                    deadline = time.time() + 5.0
                    while time.time() < deadline:
                        if proc.poll() is not None:
                            break
                        out = subprocess.run(
                            [xdotool, "search", "--onlyvisible", "--pid", str(proc.pid)],
                            capture_output=True, text=True,
                        ).stdout.strip().splitlines()
                        if out:
                            wid = out[0]
                            break
                        time.sleep(0.05)
                    self.assertIsNone(proc.poll(), f"run {run}: exited early ({proc.returncode})")
                    self.assertTrue(wid, f"run {run}: window did not appear")
                    subprocess.run([xdotool, "windowfocus", "--sync", wid],
                                   capture_output=True, text=True)
                    for _ in range(4):
                        if proc.poll() is not None:
                            break
                        subprocess.run([xdotool, "key", "--window", wid, "Tab"],
                                       capture_output=True, text=True)
                        time.sleep(0.2)
                    time.sleep(0.15)
                    rc = proc.poll()
                    if rc is not None:
                        _out, err = proc.communicate(timeout=5)
                        self.fail(f"run {run}: crashed on early Tabs (rc={rc}): {err}")
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=5)

    def test_embedded_in_settings(self):
        with tempfile.TemporaryDirectory(prefix="ly-preview-688-") as tmp:
            config = os.path.join(tmp, "config.ini")
            shutil.copyfile(os.path.join(CORE, "packages", "ly", "config.ini"), config)
            shell = load_settings_window(self)
            host = self.dg.EmbeddedSettingsPage(shell.win)
            app = ls.LoginScreenSettings(self.dg, self.Gtk, self.Gdk, self.GLib, config, host=host)
            shell.win.show_all()
            host.show_all()
            self.pump(0.4)
            try:
                self.assertIs(app.win, host)
                self.check_page(app)
            finally:
                app.on_destroy()
                shell.win.destroy()
                self.pump(0.1)


def load_settings_window(test):
    spec = importlib.util.spec_from_file_location(
        "settings_window_688", os.path.join(HYPR, "settings-window.py"))
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get("settings_window_688")
    sys.modules["settings_window_688"] = module

    def restore():
        if previous is None:
            sys.modules.pop("settings_window_688", None)
        else:
            sys.modules["settings_window_688"] = previous

    test.addCleanup(restore)
    spec.loader.exec_module(module)
    return module.SettingsShell(test.dg, test.Gtk, test.GLib)


def current_settings(path):
    return ls.current_settings(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
