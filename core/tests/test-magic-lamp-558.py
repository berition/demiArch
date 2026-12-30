#!/usr/bin/env python3
"""Regression tests for constant-width magic-lamp borders (#558).

The captured window border is part of the frame texture, so the funnel used to thin it as
the window narrowed. With --border-pads, the mesh texture coordinates are remapped so each
side's captured border keeps its on-screen width (measured perpendicular to slanted walls)
on both the Cairo and GL renderers, while the unwarped first/last frame stays unchanged.
Also covers pad parsing, the narrow-neck fallback, and minimize.sh passing the pads.
"""

import importlib.machinery
import importlib.util
import os
import sys
import unittest

try:
    import cairo
except ImportError:  # pragma: no cover
    cairo = None

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MAGIC_LAMP_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "magic-lamp.py")
MINIMIZE_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "minimize.sh")


def load_magic_lamp():
    loader = importlib.machinery.SourceFileLoader("magic_lamp_558", MAGIC_LAMP_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


ml = load_magic_lamp()

PAD = 6  # 3 px gradient border plus 3 px borders-plus-plus ring
PADS = (PAD, PAD, PAD, PAD)
WIN_W, WIN_H = 912, 712
SCREEN = (2560, 1440)
BG = (0.1, 0.3, 0.2)
SETUPS = {
    "bottom": (ml.Rect(800, 300, WIN_W, WIN_H), ml.Rect(1200, 1390, 200, 50)),
    "top": (ml.Rect(800, 400, WIN_W, WIN_H), ml.Rect(1200, 0, 200, 50)),
    "left": (ml.Rect(900, 300, WIN_W, WIN_H), ml.Rect(0, 600, 50, 200)),
    "right": (ml.Rect(300, 300, WIN_W, WIN_H), ml.Rect(2500, 600, 50, 200)),
}


def window_surface():
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIN_W, WIN_H)
    c = cairo.Context(s)
    c.set_source_rgb(0, 0, 0)
    c.paint()
    g = cairo.LinearGradient(0, 0, WIN_W, WIN_H)
    g.add_color_stop_rgb(0, 0.75, 0.6, 1.0)
    g.add_color_stop_rgb(1, 1.0, 0.6, 0.8)
    c.set_source(g)
    c.rectangle(3, 3, WIN_W - 6, WIN_H - 6)
    c.fill()
    c.set_source_rgb(0.9, 0.9, 0.92)
    c.rectangle(PAD, PAD, WIN_W - 2 * PAD, WIN_H - 2 * PAD)
    c.fill()
    return ml.mask_rounded_surface(cairo, s, 38, 10)


def frame_for(edge, t, direction="minimize", target=None):
    source, tgt = SETUPS[edge]
    return ml.compute_funnel_frame(source, target or tgt, t, edge=edge, direction=direction)


def render_cairo(source, frame, pads):
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, *SCREEN)
    ctx = cairo.Context(out)
    ctx.set_source_rgb(*BG)
    ctx.paint()
    ml.draw_funnel_cairo(cairo, ctx, source, frame, 1.0, 1.0, 1.0,
                         border_pads=pads, source_size=(WIN_W, WIN_H))
    out.flush()
    return out


class TestBorderPadParsing(unittest.TestCase):
    def test_parse(self):
        self.assertIsNone(ml.parse_border_pads(None))
        self.assertIsNone(ml.parse_border_pads(""))
        self.assertEqual(ml.parse_border_pads("6,6,6,6"), (6.0, 6.0, 6.0, 6.0))
        # Negative pads mean the monitor trimmed into the client: no border on that side.
        self.assertEqual(ml.parse_border_pads("-3,2,6,0"), (0.0, 2.0, 6.0, 0.0))
        for bad in ("1,2", "a,b,c,d", "1,2,3,nan"):
            with self.assertRaises(ValueError):
                ml.parse_border_pads(bad)

    def test_no_pads_leaves_mesh_unchanged(self):
        mesh = ml.build_funnel_mesh(frame_for("bottom", 0.4))
        self.assertIs(ml.apply_border_widths(mesh, None, (WIN_W, WIN_H)), mesh)
        self.assertIs(ml.apply_border_widths(mesh, (0, 0, 0, 0), (WIN_W, WIN_H)), mesh)
        self.assertNotIn("border_columns", mesh)


class TestBorderMesh(unittest.TestCase):
    def test_unwarped_frame_keeps_identity_mapping(self):
        for edge in SETUPS:
            for direction, t in (("minimize", 0.0), ("restore", 1.0)):
                with self.subTest(edge=edge, direction=direction):
                    mesh = ml.apply_border_widths(
                        ml.build_funnel_mesh(frame_for(edge, t, direction)), PADS, (WIN_W, WIN_H)
                    )
                    self.assertTrue(mesh.get("border_columns"))
                    vertical = mesh["vertical"]
                    across = WIN_W if vertical else WIN_H
                    for row in mesh["rows"]:
                        cols = row["cols"]
                        width = cols[3][0] - cols[0][0]
                        self.assertAlmostEqual(width, across, delta=0.01)
                        for pos, c in cols:
                            self.assertAlmostEqual((pos - cols[0][0]) / width, c, delta=0.002)
                    rows = mesh["rows"]
                    span = rows[-1]["along"] - rows[0]["along"]
                    along = WIN_H if vertical else WIN_W
                    self.assertAlmostEqual(span, along, delta=0.01)
                    for row in rows:
                        self.assertAlmostEqual((row["along"] - rows[0]["along"]) / span, row["t"], delta=0.002)

    def test_border_columns_keep_pad_width(self):
        for edge in SETUPS:
            with self.subTest(edge=edge):
                mesh = ml.apply_border_widths(
                    ml.build_funnel_mesh(frame_for(edge, 0.45)), PADS, (WIN_W, WIN_H)
                )
                checked = 0
                for row in mesh["rows"]:
                    cols = row["cols"]
                    if cols[3][0] - cols[0][0] < 4 * PAD:
                        continue
                    # Horizontal extent times cos(slope) is the perpendicular width.
                    left = (cols[1][0] - cols[0][0]) / (1.0 + row["m0"] ** 2) ** 0.5
                    right = (cols[3][0] - cols[2][0]) / (1.0 + row["m1"] ** 2) ** 0.5
                    self.assertAlmostEqual(left, PAD, delta=0.01)
                    self.assertAlmostEqual(right, PAD, delta=0.01)
                    self.assertAlmostEqual(cols[1][1], PAD / (WIN_W if mesh["vertical"] else WIN_H))
                    checked += 1
                self.assertGreater(checked, 5)

    def test_axis_borders_keep_pad_width(self):
        mesh = ml.apply_border_widths(
            ml.build_funnel_mesh(frame_for("bottom", 0.45)), PADS, (WIN_W, WIN_H)
        )
        rows = mesh["rows"]
        start, end = rows[0]["along"], rows[-1]["along"]
        top = [r for r in rows if abs(r["along"] - (start + PAD)) < 1e-6]
        bottom = [r for r in rows if abs(r["along"] - (end - PAD)) < 1e-6]
        self.assertEqual(len(top), 1)
        self.assertEqual(len(bottom), 1)
        self.assertAlmostEqual(top[0]["t"], PAD / WIN_H)
        self.assertAlmostEqual(bottom[0]["t"], 1.0 - PAD / WIN_H)

    def test_clamped_side_without_border_is_not_given_one(self):
        mesh = ml.apply_border_widths(
            ml.build_funnel_mesh(frame_for("bottom", 0.45)), (0, PAD, PAD, PAD), (WIN_W, WIN_H)
        )
        for row in mesh["rows"]:
            cols = row["cols"]
            self.assertAlmostEqual(cols[1][0], cols[0][0])
            self.assertEqual(cols[1][1], 0.0)

    def test_narrow_neck_scales_borders_to_meet(self):
        mesh = ml.apply_border_widths(
            ml.build_funnel_mesh(frame_for("bottom", 0.8, target=ml.Rect(1250, 1390, 8, 50))),
            PADS, (WIN_W, WIN_H),
        )
        narrow = [r for r in mesh["rows"] if r["side1"] - r["side0"] < 2 * PAD]
        self.assertTrue(narrow)
        for row in narrow:
            cols = row["cols"]
            self.assertLessEqual(cols[1][0], cols[2][0] + 1e-6)
            self.assertGreaterEqual(cols[1][0], cols[0][0] - 1e-6)
            self.assertLessEqual(cols[2][0], cols[3][0] + 1e-6)
            # Both sides shrink by the same factor.
            self.assertAlmostEqual(cols[1][0] - cols[0][0], cols[3][0] - cols[2][0], delta=0.01)


@unittest.skipIf(cairo is None, "pycairo not available")
class TestCairoBorderWidth(unittest.TestCase):
    def test_identity_frame_matches_unmodified_render(self):
        source = window_surface()
        for edge in SETUPS:
            with self.subTest(edge=edge):
                frame = frame_for(edge, 0.0)
                a = render_cairo(source, frame, None)
                b = render_cairo(source, frame, PADS)
                da, db = bytes(a.get_data()), bytes(b.get_data())
                diff = sum(
                    1 for i in range(0, len(da), 4)
                    if max(abs(da[i + k] - db[i + k]) for k in range(4)) > 8
                )
                self.assertLessEqual(diff, 20, f"{edge}: identity frame changed by {diff} pixels")

class TestMinimizePassesPads(unittest.TestCase):
    def test_frame_args_passes_border_pads(self):
        with open(MINIMIZE_PATH, encoding="utf-8") as fh:
            text = fh.read()
        start = text.index("frame_args() {")
        body = text[start:text.index("\n}\n", start)]
        self.assertIn("--border-pads", body)
        self.assertIn("${f[0]},${f[1]},${f[2]},${f[3]}", body)


if __name__ == "__main__":
    unittest.main()
