#!/usr/bin/env python3
"""Regression tests for smooth Magic Lamp curve edges (#514).

Covers the shared triangle-strip mesh (row continuity and q-weighted bilinear texture
coordinates across both triangles of every trapezoid, for all four dock edges), renderer
selection (--renderer and DEMIARCH_MAGIC_LAMP_RENDERER), GL failure handling and the
overlay's fallback to the smooth Cairo renderer, an offscreen EGL pbuffer render of the
GL mesh program (skipped when EGL or a GL library is missing), and the Cairo fallback's
t = 0.5 frames for the bottom and right docks (smooth slanted outer walls, border along
the curve, rounded corners, undistorted t = 0).
"""

import ctypes
import importlib.machinery
import importlib.util
import os
import sys
import unittest

try:
    import cairo
except ImportError:  # pragma: no cover - pycairo is optional outside the desktop tests
    cairo = None

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MAGIC_LAMP_PATH = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr", "magic-lamp.py")


def load_magic_lamp():
    loader = importlib.machinery.SourceFileLoader("magic_lamp_514", MAGIC_LAMP_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


ml = load_magic_lamp()

WIN_W, WIN_H = 1400, 1000
SCREEN = (3840, 2160)
SETUPS = {
    "bottom": (ml.Rect(1200, 300, WIN_W, WIN_H), ml.Rect(1800, 2100, 200, 50)),
    "top": (ml.Rect(1200, 800, WIN_W, WIN_H), ml.Rect(1800, 0, 200, 50)),
    "left": (ml.Rect(1800, 500, WIN_W, WIN_H), ml.Rect(0, 1000, 50, 200)),
    "right": (ml.Rect(600, 500, WIN_W, WIN_H), ml.Rect(3790, 1000, 50, 200)),
}


def frame_for(edge, t):
    source, target = SETUPS[edge]
    return ml.compute_funnel_frame(source, target, t, edge=edge)


def window_surface(w=WIN_W, h=WIN_H, radius=24, border=2):
    """A light window with a dark grid, a red border and rounded corners."""
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(s)
    c.set_source_rgb(0.93, 0.93, 0.95)
    c.paint()
    c.set_source_rgb(0.1, 0.1, 0.1)
    c.set_line_width(1)
    for x in range(0, w, 40):
        c.move_to(x + 0.5, 0)
        c.line_to(x + 0.5, h)
    for y in range(0, h, 40):
        c.move_to(0, y + 0.5)
        c.line_to(w, y + 0.5)
    c.stroke()
    c.set_source_rgb(0.9, 0.05, 0.05)
    c.rectangle(border / 2, border / 2, w - border, h - border)
    c.set_line_width(border)
    c.stroke()
    return ml.mask_rounded_surface(cairo, s, radius)


def surface_pixels(surface):
    surface.flush()
    w, h, stride = surface.get_width(), surface.get_height(), surface.get_stride()
    data = bytes(surface.get_data())
    return w, h, stride, data


def barycentric(p, a, b, c):
    d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    w0 = ((b[1] - c[1]) * (p[0] - c[0]) + (c[0] - b[0]) * (p[1] - c[1])) / d
    w1 = ((c[1] - a[1]) * (p[0] - c[0]) + (a[0] - c[0]) * (p[1] - c[1])) / d
    return w0, w1, 1.0 - w0 - w1


class TestFunnelMesh(unittest.TestCase):
    def test_rows_are_continuous_and_vertices_alternate_sides(self):
        for edge in SETUPS:
            with self.subTest(edge=edge):
                frame = frame_for(edge, 0.5)
                mesh = ml.build_funnel_mesh(frame)
                rows = mesh["rows"]
                slices = frame["slices"]
                self.assertEqual(len(rows), len(slices) + 1)
                vertical = edge in ("bottom", "top")
                self.assertEqual(mesh["vertical"], vertical)
                along = [r["along"] for r in rows]
                diffs = [b - a for a, b in zip(along, along[1:])]
                self.assertTrue(all(d > 0 for d in diffs) or all(d < 0 for d in diffs))
                # Interior rows sit on the boundary between neighbouring slices.
                for j in range(1, len(rows) - 1):
                    prev, cur = slices[j - 1], slices[j]
                    if vertical:
                        prev_end, cur_start = prev["dst"][1] + prev["dst"][3], cur["dst"][1]
                    else:
                        prev_end, cur_start = prev["dst"][0] + prev["dst"][2], cur["dst"][0]
                    self.assertAlmostEqual(rows[j]["along"], (prev_end + cur_start) * 0.5, places=6)
                    self.assertGreaterEqual(rows[j]["along"], min(prev_end, cur_start) - 1e-6)
                    self.assertLessEqual(rows[j]["along"], max(prev_end, cur_start) + 1e-6)
                # Texture coordinate runs from 0 to 1 along the funnel axis.
                self.assertAlmostEqual(rows[0]["t"], 0.0, places=9)
                self.assertAlmostEqual(rows[-1]["t"], 1.0, places=9)
                ts = [r["t"] for r in rows]
                self.assertTrue(all(b >= a - 1e-9 for a, b in zip(ts, ts[1:])))
                # Vertices alternate side0, side1 and lie on the row.
                verts = mesh["vertices"]
                self.assertEqual(len(verts), 2 * len(rows))
                self.assertEqual(mesh["strip"], list(range(len(verts))))
                for j, r in enumerate(rows):
                    v0, v1 = verts[2 * j], verts[2 * j + 1]
                    if vertical:
                        self.assertEqual((v0[0], v0[1]), (r["side0"], r["along"]))
                        self.assertEqual((v1[0], v1[1]), (r["side1"], r["along"]))
                    else:
                        self.assertEqual((v0[0], v0[1]), (r["along"], r["side0"]))
                        self.assertEqual((v1[0], v1[1]), (r["along"], r["side1"]))
                    self.assertLess(r["side0"], r["side1"])
                # The silhouette is a closed outline through both walls of every row.
                self.assertEqual(len(ml.funnel_silhouette(mesh)), 2 * len(rows))

    def test_q_weighted_uvs_match_bilinear_in_both_triangles(self):
        for edge in SETUPS:
            with self.subTest(edge=edge):
                mesh = ml.build_funnel_mesh(frame_for(edge, 0.5))
                rows = mesh["rows"]
                attrs = ml.gl_mesh_attributes(mesh)
                self.assertEqual(len(attrs), 2 * len(rows))
                vertical = mesh["vertical"]
                worst = 0.0
                affine_worst = 0.0
                checked = 0
                for j in range(len(rows) - 1):
                    quad = attrs[2 * j:2 * j + 4]
                    ra, rb = rows[j], rows[j + 1]
                    for (x, y, aq, q, _along), row, side in (
                        (quad[0], ra, 0), (quad[1], ra, 1), (quad[2], rb, 0), (quad[3], rb, 1)
                    ):
                        self.assertAlmostEqual(q, max(1e-4, row["side1"] - row["side0"]), places=6)
                        self.assertAlmostEqual(aq / q, float(side), places=6)
                    # Strip triangles: (s0j, s1j, s0j+1) and (s1j, s0j+1, s1j+1).
                    for tri in ((quad[0], quad[1], quad[2]), (quad[1], quad[2], quad[3])):
                        for f in (0.15, 0.5, 0.85):
                            along = ra["along"] + (rb["along"] - ra["along"]) * f
                            s0 = ra["side0"] + (rb["side0"] - ra["side0"]) * f
                            s1 = ra["side1"] + (rb["side1"] - ra["side1"]) * f
                            for u in (0.05, 0.25, 0.5, 0.75, 0.95):
                                side = s0 + (s1 - s0) * u
                                p = (side, along) if vertical else (along, side)
                                w = barycentric(p, tri[0][:2], tri[1][:2], tri[2][:2])
                                if min(w) < -1e-9:
                                    continue
                                checked += 1
                                aq = sum(w[k] * tri[k][2] for k in range(3))
                                q = sum(w[k] * tri[k][3] for k in range(3))
                                al = sum(w[k] * tri[k][4] for k in range(3))
                                exp_along = ra["t"] + (rb["t"] - ra["t"]) * f
                                worst = max(worst, abs(aq / q - u), abs(al - exp_along))
                                plain = sum(w[k] * tri[k][2] / tri[k][3] for k in range(3))
                                affine_worst = max(affine_worst, abs(plain - u))
                self.assertGreater(checked, 100)
                self.assertLess(worst, 1e-9, f"{edge}: q-weighted UV error {worst}")
                # Plain per-triangle affine interpolation would disagree across the diagonal.
                self.assertGreater(affine_worst, 1e-3)


class TestRendererSelection(unittest.TestCase):
    def test_default_is_auto(self):
        self.assertEqual(ml.resolve_renderer(None, {}), "auto")

    def test_environment_variable(self):
        for value in ml.RENDERERS:
            self.assertEqual(ml.resolve_renderer(None, {ml.RENDERER_ENV: value}), value)
        self.assertEqual(ml.resolve_renderer(None, {ml.RENDERER_ENV: " GL "}), "gl")
        self.assertEqual(ml.resolve_renderer(None, {ml.RENDERER_ENV: "vulkan"}), "auto")

    def test_flag_overrides_environment(self):
        self.assertEqual(ml.resolve_renderer("cairo", {ml.RENDERER_ENV: "gl"}), "cairo")
        self.assertEqual(ml.resolve_renderer("gl", {ml.RENDERER_ENV: "cairo"}), "gl")
        self.assertEqual(ml.resolve_renderer("bogus", {ml.RENDERER_ENV: "cairo"}), "cairo")

    def test_cli_flag(self):
        parser = ml.build_parser()
        self.assertIsNone(parser.parse_args(["animate", "minimize", "0x1"]).renderer)
        for value in ("auto", "gl", "cairo"):
            self.assertEqual(parser.parse_args(["animate", "minimize", "0x1", "--renderer", value]).renderer, value)
        with self.assertRaises(SystemExit):
            parser.parse_args(["animate", "minimize", "0x1", "--renderer", "vulkan"])
        self.assertEqual(ml.RENDERER_ENV, "DEMIARCH_MAGIC_LAMP_RENDERER")


class TestGLFallback(unittest.TestCase):
    def test_missing_gl_library_returns_none(self):
        def loader(_name):
            raise OSError("not found")

        self.assertIsNone(ml.load_gl_library(loader))

    def test_broken_program_raises_gl_unavailable(self):
        class Broken:
            pass

        with self.assertRaises((ml.GLUnavailable, AttributeError, TypeError, ValueError)):
            program = ml.GLMeshProgram(Broken())
            program.build()

    def test_overlay_falls_back_to_cairo(self):
        with open(MAGIC_LAMP_PATH, encoding="utf-8") as fh:
            src = fh.read()
        body = src[src.index("def _play_gtk_overlay("):src.index("def monitor_logical_size(")]
        # cairo is chosen explicitly, otherwise a GLArea is added and any GL failure hides it.
        self.assertIn('if renderer_choice != "cairo":', body)
        self.assertIn("def fall_back_to_cairo(reason):", body)
        realize = body[body.index("def on_gl_realize("):body.index("def on_gl_render(")]
        render = body[body.index("def on_gl_render("):body.index('if renderer_choice != "cairo":')]
        self.assertIn("fall_back_to_cairo(exc)", realize)
        self.assertIn("fall_back_to_cairo(exc)", render)
        fallback = body[body.index("def fall_back_to_cairo("):body.index("def on_draw(")]
        self.assertIn("area.hide()", fallback)
        self.assertIn("win.queue_draw()", fallback)
        draw = body[body.index("def on_draw("):body.index("def on_gl_realize(")]
        # Until GL has painted, and after any failure, the window draws the Cairo mesh.
        self.assertIn("if gl_state[\"active\"]:", draw)
        self.assertIn("draw_funnel_cairo(", draw)


def _gl_fn(lib, name, restype, *argtypes):
    try:
        fn = getattr(lib, name)
    except AttributeError:
        # libepoxy exports GL entry points as function-pointer variables named epoxy_<name>.
        address = ctypes.c_void_p.in_dll(lib, "epoxy_" + name).value
        if not address:
            raise AttributeError(name)
        fn = ctypes.CFUNCTYPE(restype, *argtypes)(address)
        return fn
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


class EGLOffscreen:
    """Minimal EGL pbuffer context for offscreen GL rendering."""

    def __init__(self, width, height):
        c = ctypes
        self.egl = c.CDLL("libEGL.so.1")
        e = self.egl
        e.eglGetDisplay.restype = c.c_void_p
        e.eglGetDisplay.argtypes = [c.c_void_p]
        e.eglInitialize.argtypes = [c.c_void_p, c.POINTER(c.c_int), c.POINTER(c.c_int)]
        e.eglBindAPI.argtypes = [c.c_uint]
        e.eglChooseConfig.argtypes = [c.c_void_p, c.POINTER(c.c_int), c.POINTER(c.c_void_p),
                                      c.c_int, c.POINTER(c.c_int)]
        e.eglCreateContext.restype = c.c_void_p
        e.eglCreateContext.argtypes = [c.c_void_p, c.c_void_p, c.c_void_p, c.POINTER(c.c_int)]
        e.eglCreatePbufferSurface.restype = c.c_void_p
        e.eglCreatePbufferSurface.argtypes = [c.c_void_p, c.c_void_p, c.POINTER(c.c_int)]
        e.eglMakeCurrent.argtypes = [c.c_void_p] * 4
        self.display = e.eglGetDisplay(None)
        major, minor = c.c_int(), c.c_int()
        if not self.display or not e.eglInitialize(self.display, c.byref(major), c.byref(minor)):
            raise RuntimeError("eglInitialize failed")
        config = c.c_void_p()
        count = c.c_int()
        context = None
        # Prefer desktop GL (GtkGLArea's default), then OpenGL ES.
        for api, renderable in ((0x30A2, 0x0008), (0x30A0, 0x0004)):
            if not e.eglBindAPI(api):
                continue
            attribs = (c.c_int * 13)(0x3033, 1, 0x3040, renderable, 0x3024, 8, 0x3023, 8,
                                     0x3022, 8, 0x3021, 8, 0x3038)
            if not e.eglChooseConfig(self.display, attribs, c.byref(config), 1, c.byref(count)):
                continue
            if count.value < 1:
                continue
            ctx_attribs = (c.c_int * 3)(0x3098, 2, 0x3038)
            context = e.eglCreateContext(self.display, config, None, ctx_attribs)
            if context:
                break
        if not context:
            raise RuntimeError("no EGL context")
        surf_attribs = (c.c_int * 5)(0x3057, width, 0x3056, height, 0x3038)
        self.surface = e.eglCreatePbufferSurface(self.display, config, surf_attribs)
        if not self.surface or not e.eglMakeCurrent(self.display, self.surface, self.surface, context):
            raise RuntimeError("EGL pbuffer unavailable")


def open_egl(width, height):
    try:
        return EGLOffscreen(width, height)
    except (OSError, RuntimeError, AttributeError):
        return None


def read_gl_surface(lib, width, height):
    """Read the framebuffer as a Cairo ARGB32 surface (GL rows are bottom-up RGBA)."""
    c = ctypes
    read = _gl_fn(lib, "glReadPixels", None, c.c_int, c.c_int, c.c_int, c.c_int,
                  c.c_uint, c.c_uint, c.c_void_p)
    buf = (c.c_ubyte * (width * height * 4))()
    read(0, 0, width, height, 0x1908, 0x1401, buf)
    data = bytes(buf)
    img = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    stride = img.get_stride()
    mv = img.get_data()
    for y in range(height):
        row = bytearray(data[(height - 1 - y) * width * 4:(height - y) * width * 4])
        if sys.byteorder == "little":
            row[0::4], row[2::4] = row[2::4], row[0::4]
        mv[y * stride:y * stride + width * 4] = row
    img.mark_dirty()
    return img


BG = (0.2, 0.3, 0.4)


def composite(surface):
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, surface.get_width(), surface.get_height())
    c = cairo.Context(out)
    c.set_source_rgb(*BG)
    c.paint()
    c.set_source_surface(surface, 0, 0)
    c.paint()
    return out


def render_cairo(source, frame):
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, *SCREEN)
    c = cairo.Context(out)
    ml.draw_funnel_cairo(cairo, c, source, frame, 1.0, 1.0, frame["alpha"])
    return out


def content_mask_rows(surface, transparent_bg):
    """For each scanline across the funnel axis, the content span (lo, hi) or None."""
    w, h, stride, data = surface_pixels(surface)
    bg = tuple(int(round(v * 255)) for v in reversed(BG))
    rows = []
    for y in range(h):
        base = y * stride
        xs = []
        for x in range(w):
            o = base + x * 4
            if transparent_bg:
                if data[o + 3] > 10:
                    xs.append(x)
            elif max(abs(data[o + i] - bg[i]) for i in range(3)) > 10:
                xs.append(x)
        rows.append((xs[0], xs[-1]) if len(xs) >= 20 else None)
    return rows


def transpose_surface(surface):
    w, h = surface.get_width(), surface.get_height()
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, h, w)
    c = cairo.Context(out)
    m = cairo.Matrix(0, 1, 1, 0, 0, 0)
    c.transform(m)
    c.set_source_surface(surface, 0, 0)
    c.get_source().set_filter(cairo.FILTER_NEAREST)
    c.paint()
    return out


def wall_stats(surface, edge, transparent_bg):
    """Max edge jump between consecutive scanlines and border coverage along both walls."""
    vertical = edge in ("bottom", "top")
    s = surface if vertical else transpose_surface(surface)
    spans = content_mask_rows(s, transparent_bg)
    present = [i for i, sp in enumerate(spans) if sp is not None]
    lo_i, hi_i = present[0], present[-1]
    trim = int((hi_i - lo_i) * 0.06)
    idx = range(lo_i + trim, hi_i - trim + 1)
    w, h, stride, data = surface_pixels(s)
    max_jump = 0
    hits = [0, 0]
    total = 0
    prev = None
    for i in idx:
        sp = spans[i]
        if sp is None:
            continue
        if prev is not None:
            max_jump = max(max_jump, abs(sp[0] - prev[0]), abs(sp[1] - prev[1]))
        prev = sp
        total += 1
        for side, start, step in ((0, sp[0], 1), (1, sp[1], -1)):
            best = 0
            for k in range(5):
                o = i * stride + (start + step * k) * 4
                # Redness: R minus the larger of G and B (premultiplied or opaque).
                best = max(best, data[o + 2] - max(data[o + 1], data[o]))
            if best > 25:
                hits[side] += 1
    return max_jump, [hh / max(1, total) for hh in hits]


def corner_content(surface, transparent_bg):
    w, h, stride, data = surface_pixels(surface)
    bg = tuple(int(round(v * 255)) for v in reversed(BG))

    def is_content(x, y):
        o = y * stride + x * 4
        if transparent_bg:
            return data[o + 3] > 10
        return max(abs(data[o + i] - bg[i]) for i in range(3)) > 10

    xs, ys = [], []
    for y in range(h):
        for x in range(w):
            if is_content(x, y):
                xs.append(x)
                ys.append(y)
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    return [is_content(x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]


@unittest.skipIf(cairo is None, "pycairo not available")
class TestCairoFallbackFrames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = window_surface()

    def test_t0_is_undistorted(self):
        sw, sh, sstride, sdata = surface_pixels(self.source)
        for edge in ("bottom", "right"):
            with self.subTest(edge=edge):
                source_rect = SETUPS[edge][0]
                out = render_cairo(self.source, frame_for(edge, 0.0))
                w, h, stride, data = surface_pixels(out)
                ox, oy = int(source_rect.x), int(source_rect.y)
                worst = 0
                inside = 0
                for y in range(h):
                    for x in range(w):
                        o = y * stride + x * 4
                        if ox <= x < ox + sw and oy <= y < oy + sh:
                            so = (y - oy) * sstride + (x - ox) * 4
                            worst = max(worst, max(abs(data[o + i] - sdata[so + i]) for i in range(4)))
                        else:
                            inside += data[o + 3]
                self.assertLessEqual(worst, 40)
                self.assertEqual(inside, 0)

    def test_t_half_has_smooth_walls_border_and_rounded_corners(self):
        for edge in ("bottom", "right"):
            with self.subTest(edge=edge):
                out = render_cairo(self.source, frame_for(edge, 0.5))
                max_jump, border = wall_stats(out, edge, transparent_bg=True)
                # A staircase would jump several pixels sideways at each slice boundary.
                self.assertLessEqual(max_jump, 1, f"{edge}: outer wall jumps {max_jump}px")
                for side in border:
                    self.assertGreater(side, 0.8, f"{edge}: border coverage {border}")
                self.assertEqual(corner_content(out, transparent_bg=True), [False] * 4)


@unittest.skipIf(cairo is None, "pycairo not available")
class TestGLMeshProgramOffscreen(unittest.TestCase):
    def test_offscreen_egl_render(self):
        egl = open_egl(*SCREEN)
        if egl is None:
            self.skipTest("EGL pbuffer context unavailable")
        lib = ml.load_gl_library()
        if lib is None:
            self.skipTest("no GL library")
        source = window_surface()
        try:
            program = ml.GLMeshProgram(lib)
            program.build()
            program.upload_texture(source)
        except Exception as exc:  # GL driver cannot compile or link here
            self.skipTest(f"GL mesh program unavailable: {exc}")
        for edge in ("bottom", "right"):
            with self.subTest(edge=edge):
                frame = frame_for(edge, 0.5)
                program.draw(ml.build_funnel_mesh(frame), SCREEN, SCREEN, 1.0)
                out = composite(read_gl_surface(lib, *SCREEN))
                max_jump, border = wall_stats(out, edge, transparent_bg=False)
                self.assertLessEqual(max_jump, 1, f"{edge}: outer wall jumps {max_jump}px")
                for side in border:
                    self.assertGreater(side, 0.6, f"{edge}: border coverage {border}")
                self.assertEqual(corner_content(out, transparent_bg=False), [False] * 4)
                # t = 0 draws the window undistorted at its source position.
                program.draw(ml.build_funnel_mesh(frame_for(edge, 0.0)), SCREEN, SCREEN, 1.0)
                zero = composite(read_gl_surface(lib, *SCREEN))
                ref = composite(render_cairo(source, frame_for(edge, 0.0)))
                zw, zh, zs, zd = surface_pixels(zero)
                _rw, _rh, rs, rd = surface_pixels(ref)
                diff = 0
                for y in range(0, zh, 2):
                    for x in range(0, zw, 2):
                        o = y * zs + x * 4
                        r = y * rs + x * 4
                        if max(abs(zd[o + i] - rd[r + i]) for i in range(3)) > 40:
                            diff += 1
                self.assertEqual(diff, 0, f"{edge}: t=0 GL frame differs from Cairo")


if __name__ == "__main__":
    unittest.main(verbosity=2)
