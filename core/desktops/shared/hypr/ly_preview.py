"""Cairo preview of the ly 1.4.1 login screen (demiArch #688).

The layout and the animations are ported from ly 1.4.1 (fairyglade/ly, WTFPL):
src/main.zig, src/animations/*.zig and ly-ui/src. Source references below are to that tag.
Importing this module does not import GTK.
"""
import datetime
import math
import random
import struct
import unicodedata

import cairo

# A 1920x1080 console with the 8x16 console font is 240x67 cells. The preview uses that
# grid by default so that its proportions match a real login screen.
DEFAULT_COLS = 240
DEFAULT_ROWS = 67
# Live preview widget grid: 1920x1080 with a 16x32 HiDPI console font (120x34, 16:9).
# Gives chunkier animation cells matching the VT console and keeps the small clock legible
# at settings-window preview sizes.
PREVIEW_COLS = 120
PREVIEW_ROWS = 34
MIN_COLS = 30
MIN_ROWS = 12
FONT_SIZE = 16
# Fixed cell size in preview pixels (the 8x16 console font), so the output does not depend
# on the system monospace font. Glyphs are scaled to fit these cells.
CELL_WIDTH = 8
CELL_HEIGHT = 16


def cells_for_resolution(width, height, cell_width=CELL_WIDTH, cell_height=CELL_HEIGHT):
    """Console grid for a screen resolution, e.g. 1920x1080 -> 240x67."""
    return (max(MIN_COLS, int(width) // cell_width), max(MIN_ROWS, int(height) // cell_height))

# src/config/Config.zig and src/main.zig (positionWidgets, Box.init).
INPUT_LEN = 34
MARGIN_BOX_H = 2
MARGIN_BOX_V = 1
LABELS_MAX_LENGTH = max(len(s) for s in ("login", "password", "wayland", "x11", "shell",
                                          "xinitrc", "custom"))
BIG_CHAR_WIDTH = 5
BIG_CHAR_HEIGHT = 5

BOLD = 0x01000000
UNDERLINE = 0x02000000
REVERSE = 0x04000000
ITALIC = 0x08000000
BLINK = 0x10000000
HI_BLACK = 0x20000000
BRIGHT = 0x40000000
DIM = 0x80000000

DUR_NOTE = "dur_file plays an animation file; preview shows a still frame"
HIGHLIGHT_RGB = (0.31, 0.85, 1.0)
REGIONS = ("box", "border", "hints", "background", "animation", "clock", "small_clock")
KEY_REGION = {
    "animation": "animation",
    "animation_frame_delay": "animation",
    "animation_timeout_sec": "animation",
    "bg": "background",
    "fg": "box",
    "border_fg": "border",
    "error_bg": "box",
    "error_fg": "box",
    "colormix_col1": "animation",
    "colormix_col2": "animation",
    "colormix_col3": "animation",
    "default_input": "box",
    "clock": "small_clock",
    "bigclock": "clock",
    "bigclock_12hr": "clock",
    "bigclock_seconds": "clock",
    "hide_borders": "border",
    "hide_key_hints": "hints",
    "blank_box": "box",
    "numlock": "clock",
}

DEFAULTS = {
    "animation": "none",
    "animation_frame_delay": "5",
    "animation_timeout_sec": "0",
    "bg": "0x00000000",
    "fg": "0x00FFFFFF",
    "border_fg": "0x00FFFFFF",
    "error_bg": "0x00000000",
    "error_fg": "0x01FF0000",
    "colormix_col1": "0x00FF0000",
    "colormix_col2": "0x000000FF",
    "colormix_col3": "0x20000000",
    "default_input": "login",
    "clock": "null",
    "bigclock": "none",
    "bigclock_12hr": "false",
    "bigclock_seconds": "false",
    "hide_borders": "false",
    "hide_key_hints": "false",
    "blank_box": "true",
    "numlock": "true",
    "margin_box_h": str(MARGIN_BOX_H),
    "margin_box_v": str(MARGIN_BOX_V),
    "input_len": str(INPUT_LEN),
    "edge_margin": "0",
    "box_title": "null",
    "initial_info_text": "null",
    "text_in_center": "false",
    "hide_keyboard_locks": "false",
    "hide_version_string": "false",
    "show_tty": "false",
    "shutdown_key": "F1",
    "restart_key": "F2",
    "show_password_key": "F7",
    "sleep_cmd": "null",
    "sleep_key": "F3",
    "hibernate_cmd": "null",
    "hibernate_key": "F4",
    "brightness_down_key": "F5",
    "brightness_up_key": "F6",
    "cmatrix_fg": "0x0000FF00",
    "cmatrix_head_col": "0x01FFFFFF",
    "cmatrix_min_codepoint": "0x21",
    "cmatrix_max_codepoint": "0x7B",
    "doom_fire_height": "6",
    "doom_fire_spread": "2",
    "doom_top_color": "0x00FF0000",
    "doom_middle_color": "0x00FFFF00",
    "doom_bottom_color": "0x00FFFFFF",
    "gameoflife_fg": "0x0000FF00",
    "gameoflife_entropy_interval": "10",
    "gameoflife_frame_delay": "6",
    "gameoflife_initial_density": "0.4",
    "start_cmd": "null",
}

# A fixed clock and account make every exported frame reproducible.
FIXED_TIME = datetime.datetime(2026, 1, 2, 12, 34, 56)


def parse_color(value):
    if isinstance(value, int):
        return value & 0xFFFFFFFF
    text = str(value).strip()
    if text.startswith("#") and len(text) == 7:
        return int(text[1:], 16)
    return int(text, 0) & 0xFFFFFFFF


# Linux kernel VT default 16-color palette (drivers/tty/vt/vt.c default_red/grn/blu),
# indexed by VGA hue (r<<2 | g<<1 | b) + (8 if bold/bright).
# Assumption: ly 1.4.1 runs on a Linux virtual console (TERM=linux) with full_color=true
# (termbox2 TB_OUTPUT_TRUECOLOR), where the kernel VT driver quantizes 24-bit SGR colors
# via rgb_foreground() and rgb_background() against this default 16-color palette.
# A custom kernel palette, QEMU console palette override, or kmscon may differ slightly.
VT_PALETTE = (
    (0x00, 0x00, 0x00),  # 0: black
    (0x00, 0x00, 0xAA),  # 1: blue
    (0x00, 0xAA, 0x00),  # 2: green
    (0x00, 0xAA, 0xAA),  # 3: cyan
    (0xAA, 0x00, 0x00),  # 4: red
    (0xAA, 0x00, 0xAA),  # 5: magenta
    (0xAA, 0x55, 0x00),  # 6: brown / dark yellow
    (0xAA, 0xAA, 0xAA),  # 7: light gray
    (0x55, 0x55, 0x55),  # 8: dark gray (bright black)
    (0x55, 0x55, 0xFF),  # 9: bright blue
    (0x55, 0xFF, 0x55),  # 10: bright green
    (0x55, 0xFF, 0xFF),  # 11: bright cyan
    (0xFF, 0x55, 0x55),  # 12: bright red
    (0xFF, 0x55, 0xFF),  # 13: bright magenta
    (0xFF, 0xFF, 0x55),  # 14: bright yellow
    (0xFF, 0xFF, 0xFF),  # 15: bright white
)


def rgb_of(color, foreground=False, palette=None):
    """Map a ly/termbox2 color value to RGB using the Linux VT default 16-color palette.

    palette, when given, is the palette of the console after demiarch-startup.sh (#140).
    """
    if palette is None:
        palette = VT_PALETTE
    if color & HI_BLACK:
        return palette[0]
    rgb = color & 0x00FFFFFF
    if rgb == 0:
        if not foreground:
            return palette[0]
        bright = bool(color & (BOLD | BRIGHT)) and not bool(color & DIM)
        return palette[15 if bright else 7]
    r = (rgb >> 16) & 255
    g = (rgb >> 8) & 255
    b = rgb & 255
    if foreground:
        # drivers/tty/vt/vt.c: rgb_foreground()
        mx = max(r, g, b)
        half = mx // 2
        hue = (4 if r > half else 0) | (2 if g > half else 0) | (1 if b > half else 0)
        if hue == 7 and mx <= 0x55:
            hue = 0
            bright = True
        elif mx > 0xAA:
            bright = True
        else:
            bright = False
        if color & (BOLD | BRIGHT):
            bright = True
        if color & DIM:
            bright = False
        return palette[hue + (8 if bright else 0)]
    # drivers/tty/vt/vt.c: rgb_background() ("For backgrounds, err on the dark side.")
    hue = (4 if (r & 0x80) else 0) | (2 if (g & 0x80) else 0) | (1 if (b & 0x80) else 0)
    return palette[hue]


STARTUP_SCRIPT = "demiarch-startup.sh"


def console_palette(settings):
    """The Linux VT palette ly draws with, or None for the default palette.

    With animation = none, ly clears the screen to the terminal default. When start_cmd is
    demiArch's startup script, that script recolors palette entry 0, and the entry the
    configured bg maps to, with the bg color, on ly's own virtual console.
    """
    start = str(settings.get("start_cmd") or "")
    if STARTUP_SCRIPT not in start or str(settings.get("animation")) != "none":
        return None
    try:
        bg = parse_color(settings.get("bg", "0x00000000"))
    except ValueError:
        return None
    rgb = bg & 0x00FFFFFF
    if rgb == 0 or bg & HI_BLACK:
        return None
    r, g, b = (rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255
    slot = (4 if r >= 128 else 0) | (2 if g >= 128 else 0) | (1 if b >= 128 else 0)
    palette = list(VT_PALETTE)
    exact = (r, g, b)
    palette[0] = exact
    palette[slot] = exact
    return tuple(palette)


def _num(value):
    return int(str(value).strip(), 0) if not isinstance(value, int) else value


def _f32(value):
    return _F32.unpack(_F32.pack(value))[0]


_F32 = struct.Struct("<f")


def colormix_index(x, y, cols, rows, frame, cos_mod, sin_mod):
    """Palette index for one cell. src/animations/ColorMix.zig, fn draw.

    ly increments its frame counter on every draw, so the first visible frame has frame=1.
    """
    time = _f32(frame * _f32(0.01))
    ux = _f32((x * 2 - cols) / (rows * 2))
    uy = _f32((y * 2 - rows) / rows)
    vx = vy = _f32(ux + uy)
    for _ in range(3):
        ln = _f32(math.sqrt(_f32(_f32(ux * ux) + _f32(uy * uy))))
        vx = _f32(vx + _f32(ux + ln))
        vy = _f32(vy + _f32(uy + ln))
        cx = math.cos(_f32(_f32(cos_mod + _f32(vy * _f32(0.2))) + _f32(time * _f32(0.1))))
        sy = math.sin(_f32(_f32(sin_mod + vx) - _f32(time * _f32(0.1))))
        ux = _f32(ux + 0.5 * _f32(cx))
        uy = _f32(uy + 0.5 * _f32(sy))
        d = _f32(_f32(math.cos(_f32(ux + uy))) - _f32(math.sin(_f32(_f32(ux * _f32(0.7)) - uy))))
        ux = _f32(ux - d)
        uy = _f32(uy - d)
    ln = _f32(math.sqrt(_f32(_f32(ux * ux) + _f32(uy * uy))))
    return math.floor(_f32(ln * 5.0)) % 12


def _char_width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def text_width(text):
    return sum(_char_width(c) for c in text)


def _union(rects):
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[0] + r[2] for r in rects)
    y1 = max(r[1] + r[3] for r in rects)
    return (x0, y0, x1 - x0, y1 - y0)


class LyPreview:
    """A cell grid showing ly's login screen.

    Frame 0 is the first frame ly draws. step() advances one frame; render() never changes
    the animation. The clock is fixed so that exported images are reproducible; pass a
    datetime as `now` to show another time.
    """

    def __init__(self, settings_dict, cols=DEFAULT_COLS, rows=DEFAULT_ROWS, seed=0, now=None):
        if cols < 30 or rows < 12:
            raise ValueError("the preview needs at least 30 columns and 12 rows")
        self.settings = dict(DEFAULTS)
        for k, v in (settings_dict or {}).items():
            if v is not None:
                self.settings[k] = v
            elif k in DEFAULTS:
                self.settings[k] = "null"
        self.cols = int(cols)
        self.rows = int(rows)
        self.seed = seed
        self.rng = random.Random(seed)
        self.now = now or FIXED_TIME
        self.frame = 0
        self.animation = str(self.settings["animation"])
        if self.animation not in ("none", "doom", "matrix", "colormix", "gameoflife", "dur_file"):
            raise ValueError(f"unknown animation: {self.animation}")
        try:
            self.colors = {}
            for k in ("bg", "fg", "border_fg", "error_bg", "error_fg", "colormix_col1",
                      "colormix_col2", "colormix_col3", "cmatrix_fg", "cmatrix_head_col",
                      "doom_top_color", "doom_middle_color", "doom_bottom_color",
                      "gameoflife_fg"):
                self.colors[k] = parse_color(self.settings[k])
        except ValueError as err:
            raise ValueError(f"invalid color for {k}: {self.settings[k]}") from err
        self.bg = self.colors["bg"]
        self.fg = self.colors["fg"]
        self.animate = True
        self.palette_override = console_palette(self.settings)
        # TerminalBuffer.clearScreen() calls tb_clear() with default terminal attrs (black bg),
        # so when animation == "none", cells outside widgets stay terminal black.
        self.background = [self._screen_blank()] * (self.cols * self.rows)
        self._size = None

        self.cell_width = CELL_WIDTH
        self.cell_height = CELL_HEIGHT
        self.font_scale, self.ascent = _font_metrics(self.cell_width, self.cell_height)

        self._init_animation()
        self._draw_animation()

    # ------------------------------------------------------------------ settings helpers
    def _screen_blank(self):
        return (" ", 0, 0)

    def _blank(self):
        return (" ", self.fg, self.bg)

    def _opt(self, key):
        v = self.settings.get(key)
        if v is None:
            return None
        v = str(v)
        if v in ("", "null"):
            return None
        return v.replace('\\#', "#")

    def _bool(self, key):
        v = self.settings[key]
        if isinstance(v, bool):
            return v
        return str(v).strip().lower() in ("true", "1", "yes", "on")

    def _int(self, key):
        return _num(self.settings[key])

    # ---------------------------------------------------------------------- animations
    def _init_animation(self):
        w, h, rng = self.cols, self.rows, self.rng
        c = self.colors
        a = self.animation
        if a == "colormix":
            # src/animations/ColorMix.zig
            self.pattern_cos_mod = _f32(rng.random() * math.pi * 2.0)
            self.pattern_sin_mod = _f32(rng.random() * math.pi * 2.0)
            c1, c2, c3 = c["colormix_col1"], c["colormix_col2"], c["colormix_col3"]
            self.palette = []
            for fg, bg in ((c1, c2), (c2, c3), (c3, c1)):
                for ch in ("\u2588", "\u2593", "\u2592", "\u2591"):
                    self.palette.append((ch, fg, bg))
            self.mix_frames = 0
        elif a == "doom":
            # src/animations/Doom.zig
            self.fire_height = min(9, self._int("doom_fire_height"))
            self.fire_spread = min(4, self._int("doom_fire_spread"))
            self.fire_buffer = [0] * (w * (h - 1)) + [12] * w
            self.fire = [self._blank()]
            top, mid, bottom = c["doom_top_color"], c["doom_middle_color"], c["doom_bottom_color"]
            for fg, bg in ((top, self.bg), (mid, top), (bottom, mid)):
                for ch in ("\u2591", "\u2592", "\u2593", "\u2588"):
                    self.fire.append((ch, fg, bg))
            # Pre-seed the fire to steady-state height so frame 0 matches a live ly VT
            # (fire rises 1 row per step; ~max(40, h) steps reaches steady-state ~30-45 rows).
            for _ in range(max(40, h)):
                self._doom_step(paint=False)
            self._doom_paint()
        elif a == "matrix":
            # src/animations/Matrix.zig. Row 0 of dots is off-screen above the terminal.
            self.matrix_min = self._int("cmatrix_min_codepoint")
            self.matrix_range = self._int("cmatrix_max_codepoint") - self.matrix_min
            if self.matrix_range <= 0:
                raise ValueError("cmatrix_max_codepoint must be greater than cmatrix_min_codepoint")
            self.dots = [[None, False] for _ in range(w * (h + 1))]
            self.matrix_lines = {}
            for y in range(h + 1):
                for x in range(0, w, 2):
                    self.dots[y * w + x][0] = None
            for x in range(0, w, 2):
                space = rng.getrandbits(16) % h + 1
                length = rng.getrandbits(16) % (h - 3) + 3
                update = rng.getrandbits(16) % 3 + 1
                self.matrix_lines[x] = [space, length, update]
                self.dots[w + x][0] = 32
            self.matrix_frame = 3
            self.matrix_count = 0
            # Pre-seed rain columns so frame 0 shows active rain like a live ly VT.
            for _ in range(max(40, h + h // 2)):
                self._matrix_advance()
            self._matrix_paint()
        elif a == "gameoflife":
            # src/animations/GameOfLife.zig
            density = float(self.settings["gameoflife_initial_density"])
            self.life = [rng.random() < density for _ in range(w * h)]
            self.life_counter = 0
            self.life_generation = 0
            self.life_delay = self._int("gameoflife_frame_delay")
            self.life_entropy = self._int("gameoflife_entropy_interval")

    def step(self):
        self.frame += 1
        timeout = self._int("animation_timeout_sec")
        elapsed_ms = self.frame * self._int("animation_frame_delay")
        if timeout > 0 and elapsed_ms // 1000 > timeout:
            self.animate = False
        self._draw_animation()

    def _put_bg(self, x, y, cell):
        if 0 <= x < self.cols and 0 <= y < self.rows:
            self.background[y * self.cols + x] = cell

    def _draw_animation(self):
        if not self.animate:
            return
        fn = {
            "colormix": self._colormix,
            "doom": self._doom,
            "matrix": self._matrix,
            "gameoflife": self._gameoflife,
        }.get(self.animation)
        if fn:
            fn()

    def _colormix(self):
        self.mix_frames += 1
        w, h = self.cols, self.rows
        cos = math.cos
        sin = math.sin
        sqrt = math.sqrt
        pack, unpack = _F32.pack, _F32.unpack

        def f(v):
            return unpack(pack(v))[0]

        time = f(self.mix_frames * f(0.01))
        p2, p1, p7 = f(0.2), f(0.1), f(0.7)
        ta = f(time * p1)
        cm, sm = self.pattern_cos_mod, self.pattern_sin_mod
        palette = self.palette
        out = [None] * (w * h)
        # Same arithmetic as colormix_index(), inlined because this runs for every cell.
        for y in range(h):
            uy0 = f((y * 2 - h) / h)
            for x in range(w):
                ux = f((x * 2 - w) / (h * 2))
                uy = uy0
                vx = vy = f(ux + uy)
                for _ in range(3):
                    ln = f(sqrt(f(f(ux * ux) + f(uy * uy))))
                    vx = f(vx + f(ux + ln))
                    vy = f(vy + f(uy + ln))
                    ux = f(ux + 0.5 * f(cos(f(f(cm + f(vy * p2)) + ta))))
                    uy = f(uy + 0.5 * f(sin(f(f(sm + vx) - ta))))
                    d = f(f(cos(f(ux + uy))) - f(sin(f(f(ux * p7) - uy))))
                    ux = f(ux - d)
                    uy = f(uy - d)
                ln = f(sqrt(f(f(ux * ux) + f(uy * uy))))
                out[y * w + x] = palette[int(f(ln * 5.0)) % 12]
        self.background = out

    def _doom_step(self, paint=True):
        w, h = self.cols, self.rows
        buf = self.fire_buffer
        rng = self.rng
        fire = self.fire
        bg = self.background
        fh = self.fire_height
        fs = self.fire_spread
        fs2 = fs * 2
        randint = rng.randint
        for x in range(w):
            for y in range(1, h):
                src = y * w + x
                loss = randint(0, 9)
                spread = randint(0, fs2)
                dst = src - w + fs - spread
                if dst < 0:
                    dst = 0
                level = buf[src]
                new = level - 1 if loss >= fh and level > 0 else level
                buf[dst] = new
                if paint:
                    bg[src] = fire[level]
                    bg[dst] = fire[new]
            if paint:
                self._put_bg(x, h - 1, fire[12])

    def _doom_paint(self):
        w, h = self.cols, self.rows
        buf = self.fire_buffer
        fire = self.fire
        bg = self.background
        for i in range(w * (h - 1)):
            bg[i] = fire[buf[i]]
        src_cell = fire[12]
        base = (h - 1) * w
        for x in range(w):
            bg[base + x] = src_cell

    def _doom(self):
        self._doom_step(paint=True)

    def _matrix_char(self, n):
        return n % self.matrix_range + self.matrix_min

    def _matrix_advance(self):
        w, h = self.cols, self.rows
        dots = self.dots
        rng = self.rng

        def empty(v):
            return v is None or v == 32

        self.matrix_frame += 1
        if self.matrix_frame > 4:
            self.matrix_frame = 1
        for x in range(0, w, 2):
            line = self.matrix_lines[x]
            if self.matrix_frame <= line[2]:
                continue
            if dots[x][0] is None and dots[w + x][0] == 32:
                if line[0] > 0:
                    line[0] -= 1
                else:
                    n = rng.getrandbits(16)
                    line[1] = n % (h - 3) + 3
                    dots[x][0] = self._matrix_char(n)
                    line[0] = n % (h + 1)
            y = 0
            first = True
            while y <= h:
                while y <= h and empty(dots[w * y + x][0]):
                    y += 1
                if y > h:
                    break
                tail = y
                seg = 0
                while y <= h and not empty(dots[w * y + x][0]):
                    dot = dots[w * y + x]
                    dot[1] = False
                    n = rng.getrandbits(16)
                    if n % 8 == 0:
                        dot[0] = self._matrix_char(n)
                    y += 1
                    seg += 1
                if y > h:
                    dots[w * tail + x][0] = 32
                    break
                dot = dots[w * y + x]
                dot[0] = self._matrix_char(rng.getrandbits(16))
                dot[1] = True
                if seg > line[1] or not first:
                    dots[w * tail + x][0] = 32
                    dots[x][0] = None
                first = False
                y += 1

    def _matrix_paint(self):
        w, h = self.cols, self.rows
        dots = self.dots
        blank = (" ", self.colors["cmatrix_fg"], self.bg)
        fg_normal = self.colors["cmatrix_fg"]
        fg_head = self.colors["cmatrix_head_col"]
        bg_col = self.bg
        for x in range(0, w, 2):
            for y in range(1, h + 1):
                value, head = dots[w * y + x]
                if value is None or value == 32:
                    cell = blank
                else:
                    cell = (chr(value), fg_head if head else fg_normal, bg_col)
                self._put_bg(x, y - 1, cell)
                self._put_bg(x + 1, y - 1, blank)

    def _matrix(self):
        self.matrix_count += 1
        if self.matrix_count > 8:  # Matrix.zig: FRAME_DELAY = 8
            self.matrix_count = 0
            self._matrix_advance()
        self._matrix_paint()

    def _gameoflife(self):
        w, h = self.cols, self.rows
        self.life_counter += 1
        if self.life_counter >= self.life_delay:
            self.life_counter = 0
            g = self.life
            nxt = [False] * (w * h)
            for y in range(h):
                up = ((y - 1) % h) * w
                mid = y * w
                down = ((y + 1) % h) * w
                for x in range(w):
                    left = (x - 1) % w
                    right = (x + 1) % w
                    n = (g[up + left] + g[up + x] + g[up + right]
                         + g[mid + left] + g[mid + right]
                         + g[down + left] + g[down + x] + g[down + right])
                    nxt[mid + x] = n == 3 or (n == 2 and g[mid + x])
            self.life = g = nxt
            self.life_generation += 1
            if self.life_entropy > 0 and self.life_generation % self.life_entropy == 0:
                for _ in range(2):
                    cx = self.rng.randint(1, w - 2)
                    cy = self.rng.randint(1, h - 2)
                    for dy in range(3):
                        for dx in range(3):
                            if self.rng.random() < 0.4:
                                g[((cy + dy) % h) * w + (cx + dx) % w] = True
        alive = ("\u2588", self.colors["gameoflife_fg"], self.bg)
        dead = (" ", 0, self.bg)
        self.background = [alive if v else dead for v in self.life]

    # ------------------------------------------------------------------------ login UI
    def _layouts(self):
        """Cell rectangles and the composed cell grid. ly-ui/src/components/Box.zig and
        src/main.zig: positionWidgets."""
        w, h = self.cols, self.rows
        fg, bg = self.fg, self.bg
        grid = list(self.background)

        def put(x, y, cell):
            if 0 <= x < w and 0 <= y < h:
                grid[y * w + x] = cell

        def text(x, y, s, f=None, b=None, limit=None):
            f = fg if f is None else f
            b = bg if b is None else b
            start = x
            for ch in s:
                cw = _char_width(ch)
                if limit is not None and x - start >= limit:
                    break
                if cw == 0:
                    continue
                if ord(ch) < 32 or ord(ch) == 127:
                    ch = " "
                put(x, y, (ch, f, b))
                if cw == 2:
                    put(x + 1, y, ("", f, b))
                x += cw

        edge = min(self._int("edge_margin"), 3)
        small_clock_parts = []
        big_clock_parts = []
        hints = []
        if not self._bool("hide_key_hints"):
            for key, label, enabled in (
                ("shutdown_key", "shutdown", True),
                ("restart_key", "reboot", True),
                ("sleep_key", "sleep", self._opt("sleep_cmd") is not None),
                ("hibernate_key", "hibernate", self._opt("hibernate_cmd") is not None),
                ("show_password_key", "toggle password", True),
                ("brightness_down_key", "decrease brightness",
                 self._opt("brightness_down_key") is not None),
                ("brightness_up_key", "increase brightness",
                 self._opt("brightness_up_key") is not None),
            ):
                if enabled:
                    hints.append(f"{self.settings[key]} {label}")
        hint_text = " ".join(hints)
        if hint_text:
            text(edge, edge, hint_text)

        tty = "tty2" if self._bool("show_tty") else ""
        clock_fmt = self._opt("clock")
        clock = ""
        error = None
        if clock_fmt is not None:
            try:
                clock = self.now.strftime(clock_fmt)
            except ValueError:
                clock = ""
            if not clock or len(clock.encode("utf-8", "surrogateescape")) > 63:
                clock = ""
                error = "clock string too long"

        if tty:
            text(max(0, w - edge - len(tty)), edge, tty)
        if clock:
            gap = 1 if tty else 0
            cx = max(0, w - edge - text_width(clock) - len(tty) - gap)
            text(cx, edge, clock)
            small_clock_parts.append((cx, edge, max(1, text_width(clock)), 1))

        lock_y = edge + (1 if clock_fmt is not None else 0)
        if not self._bool("hide_keyboard_locks") and self._bool("numlock"):
            text(w - edge - len("numlock"), lock_y, "numlock")

        big = str(self.settings["bigclock"])
        mh = self._int("margin_box_h")
        mv = self._int("margin_box_v")
        bw = 2 * mh + self._int("input_len") + 1 + LABELS_MAX_LENGTH
        bh = 7 + 2 * mv
        bx = max(1, (w - min(w - 2, bw)) // 2)
        by = max(1, (h - min(h - 2, bh)) // 2)

        if big != "none":
            sep = ":"
            if self.animation != "none" and self.animate:
                elapsed = self.frame * self._int("animation_frame_delay")
                if (elapsed % 1000) >= 500:
                    sep = " "
            fmt = (("%I" if self._bool("bigclock_12hr") else "%H") + sep + "%M"
                   + (sep + "%S" if self._bool("bigclock_seconds") else "")
                   + ("%p" if self._bool("bigclock_12hr") else ""))
            big_text = self.now.strftime(fmt).lower()
            if bh + (BIG_CHAR_HEIGHT + 2) * 2 < h:
                half_w = w // 2
                half_label = (len(big_text) * (BIG_CHAR_WIDTH + 1)) // 2
                half_h = ((h - bh) if h > bh else h) // 2
                gx = half_w - half_label if half_w > half_label else half_w
                gy = half_h - (BIG_CHAR_HEIGHT + 2) if half_h > BIG_CHAR_HEIGHT + 2 else half_h
                glyphs = BIG_CLOCK["fa" if big == "fa" else "en"]
                for i, ch in enumerate(big_text):
                    x0 = gx + i * (BIG_CHAR_WIDTH + 1)
                    if x0 + BIG_CHAR_WIDTH >= w or gy + BIG_CHAR_HEIGHT >= h:
                        continue
                    rows = glyphs.get(ch, glyphs[" "]).split(" ")
                    for yy, row in enumerate(rows):
                        for xx, pixel in enumerate(row):
                            if pixel == "#":
                                put(x0 + xx, gy + yy, ("\u2593", fg, bg))
                big_clock_parts.append(_clip((gx, gy, min(w - gx, len(big_text) * 6 - 1), 5), w, h))

        right = min(w, bw) + bx
        bottom = min(h, bh) + by
        border = self.colors["border_fg"]
        if not self._bool("hide_borders"):
            put(bx - 1, by - 1, ("\u250c", border, bg))
            put(right, by - 1, ("\u2510", border, bg))
            put(bx - 1, bottom, ("\u2514", border, bg))
            put(right, bottom, ("\u2518", border, bg))
            for i in range(bw):
                put(bx + i, by - 1, ("\u2500", border, bg))
                put(bx + i, bottom, ("\u2500", border, bg))
            for i in range(bh):
                put(bx - 1, by + i, ("\u2502", border, bg))
                put(right, by + i, ("\u2502", border, bg))
        if self._bool("blank_box"):
            for y in range(bh):
                for x in range(bw):
                    put(bx + x, by + y, self._blank())
        title = self._opt("box_title")
        if title:
            text(bx, by - 1, title, fg, bg, bw)

        ix, iy = bx + mh, by + mv
        inner = bw - 2 * mh
        self.fields = {}
        focus = str(self.settings["default_input"])
        cursor = None

        if error:
            info, inf, inb = error, self.colors["error_fg"], self.colors["error_bg"]
        elif self._opt("preview_error"):
            info = self._opt("preview_error")
            inf, inb = self.colors["error_fg"], self.colors["error_bg"]
        else:
            # A fixed name keeps the preview the same on every machine.
            info = self._opt("initial_info_text") or "demiArch"
            inf, inb = fg, bg

        def cycle(name, x, y, width, value, f, b, center):
            put(x, y, ("<", fg, bg))
            put(x + width - 1, y, (">", fg, bg))
            avail = width - 2
            length = text_width(value)
            if name in ("session", "login") and avail >= 3:
                shown = min(length, avail - 3)
            else:
                shown = length
            offset = (avail - shown) // 2 if center and avail >= shown else 0
            text(x + 2 + offset, y, value, f, b, avail)
            self.fields[name] = (x, y, width, 1)
            return (x + offset + shown + 2, y)

        c = cycle("info_line", ix, iy, inner, info, inf, inb, True)
        if focus == "info_line":
            cursor = c
        field_x = ix + LABELS_MAX_LENGTH + 1
        field_w = bw - 2 * mh - LABELS_MAX_LENGTH - 1
        centered = self._bool("text_in_center")
        for i, (name, label, value) in enumerate((
            ("session", "wayland", "demiArch Hyprland"),
            ("login", "login", "user"),
            ("password", "password", ""),
        )):
            y = iy + 2 + i * 2
            text(ix, y, label)
            if name == "password":
                self.fields[name] = (field_x, y, field_w, 1)
                c = (field_x, y)
            else:
                c = cycle(name, field_x, y, field_w, value, fg, bg, centered)
            if focus == name:
                cursor = c

        if not self._bool("hide_version_string"):
            text(edge, h - 1 - edge, "Ly version 1.4.1")

        if self.animation == "dur_file":
            note = DUR_NOTE[:w]
            text((w - len(note)) // 2, h - 2, note)

        if cursor:
            x, y = cursor
            if 0 <= x < w and 0 <= y < h:
                ch, f, b = grid[y * w + x]
                grid[y * w + x] = (ch, f ^ REVERSE, b)

        hint_w = min(w - edge, max(1, text_width(hint_text) if hint_text else 86))
        self._small_clock_parts = [_clip(r, w, h) for r in small_clock_parts]
        self._clock_parts = [_clip(r, w, h) for r in (small_clock_parts + big_clock_parts)]
        regions = {
            "box": _clip((bx, by, bw, bh), w, h),
            "border": _clip((bx - 1, by - 1, right - bx + 2, bottom - by + 2), w, h),
            "hints": _clip((edge, edge, hint_w, 1), w, h),
            "background": (0, 0, w, h),
            "animation": (0, 0, w, h),
            "clock": _union(self._clock_parts) if self._clock_parts else (0, 0, 0, 0),
            "small_clock": _union(self._small_clock_parts) if self._small_clock_parts else (0, 0, 0, 0),
        }
        return grid, regions

    def cells(self):
        """The composed grid as a list of rows, each a list of (character, fg, bg)."""
        grid, _ = self._layouts()
        return [grid[y * self.cols:(y + 1) * self.cols] for y in range(self.rows)]

    def text(self):
        return "\n".join("".join(c[0] for c in row) for row in self.cells())

    @property
    def natural_size(self):
        return (math.ceil(self.cols * self.cell_width), math.ceil(self.rows * self.cell_height))

    def _transform(self, width, height):
        # Fit the whole console into the area, keeping the font's proportions.
        scale = min(width / (self.cols * self.cell_width), height / (self.rows * self.cell_height))
        ox = (width - self.cols * self.cell_width * scale) / 2
        oy = (height - self.rows * self.cell_height * scale) / 2
        return scale, ox, oy

    def _pixel_rect(self, rect, width, height):
        scale, ox, oy = self._transform(width, height)
        x, y, w, h = rect
        cw, ch = self.cell_width * scale, self.cell_height * scale
        x0, y0 = round(ox + x * cw), round(oy + y * ch)
        x1, y1 = round(ox + (x + w) * cw), round(oy + (y + h) * ch)
        return (x0, y0, x1 - x0, y1 - y0)

    def regions(self, width=None, height=None):
        """Highlightable parts as (x, y, width, height) in pixels of the last render, or of
        the given size."""
        if width is None or height is None:
            width, height = self._size or self.natural_size
        _, regions = self._layouts()
        return {k: self._pixel_rect(v, width, height) for k, v in regions.items()}

    def paint_highlight(self, cr, region, width, height, opacity=1.0, regions=None):
        """Draw a dashed outline, leaving the inside of the highlighted area unchanged."""
        if regions is None:
            _, regions = self._layouts()
        if region == "small_clock":
            parts = self._small_clock_parts
        elif region == "clock":
            parts = self._clock_parts
        else:
            parts = [regions[region]]
        if not parts:
            return
        cr.save()
        try:
            cr.new_path()
            cr.set_antialias(cairo.ANTIALIAS_DEFAULT)
            cr.set_line_cap(cairo.LINE_CAP_BUTT)
            cr.set_line_join(cairo.LINE_JOIN_MITER)
            cr.set_source_rgba(*HIGHLIGHT_RGB, opacity)
            for part in parts:
                x, y, w, h = self._pixel_rect(part, width, height)
                if w <= 0 or h <= 0:
                    continue
                size = min(w, h)
                if region in ("background", "animation") and size >= 40:
                    inset = 4
                    line = 3 if size >= 600 else 2
                elif region not in ("background", "animation"):
                    # Surround text and the login box so the outline keeps them readable.
                    # At the preview edge, the outline stays at that edge.
                    inset = 0
                    line = 2 if min(width, height) >= 200 else 1
                    right = min(width, x + w + line)
                    bottom = min(height, y + h + line)
                    x, y = max(0, x - line), max(0, y - line)
                    w, h = right - x, bottom - y
                    size = min(w, h)
                elif size >= 14:
                    inset, line = 1, 2 if size >= 24 else 1
                else:
                    inset, line = 0, 1
                cr.save()
                cr.rectangle(x, y, w, h)
                cr.clip()
                if size >= 3:
                    offset = inset + line / 2.0
                    rw, rh = w - 2 * offset, h - 2 * offset
                    if rw > 0 and rh > 0:
                        dash = 8 if size >= 40 else 4
                        cr.set_line_width(line)
                        cr.set_dash([dash, dash / 2.0])
                        cr.rectangle(x + offset, y + offset, rw, rh)
                        cr.stroke()
                else:
                    # A region only one or two pixels thick has room for a single line.
                    cr.set_dash([])
                    cr.set_line_width(1)
                    if w >= h:
                        cr.move_to(x, y + 0.5)
                        cr.line_to(x + w, y + 0.5)
                    else:
                        cr.move_to(x + 0.5, y)
                        cr.line_to(x + 0.5, y + h)
                    cr.stroke()
                cr.restore()
        finally:
            cr.restore()

    # ------------------------------------------------------------------------ painting
    def render(self, cairo_ctx, width, height, highlight=None):
        if highlight is not None and highlight not in REGIONS:
            raise ValueError(f"unknown highlight: {highlight} ({', '.join(REGIONS)})")
        if width <= 0 or height <= 0:
            raise ValueError("the preview size must be positive")
        self._size = (width, height)
        cr = cairo_ctx
        grid, regions = self._layouts()
        scale, ox, oy = self._transform(width, height)

        cr.save()
        try:
            cr.rectangle(0, 0, width, height)
            cr.clip()
            cr.set_source_rgb(0.0, 0.0, 0.0)
            cr.paint()

            # Snap cell edges to whole pixels so that adjacent cells leave no seams.
            cw, ch = self.cell_width * scale, self.cell_height * scale
            xs = [round(ox + i * cw) for i in range(self.cols + 1)]
            ys = [round(oy + j * ch) for j in range(self.rows + 1)]

            # Backgrounds first, grouped by color.
            rows_bg = {}
            for y in range(self.rows):
                x = 0
                while x < self.cols:
                    cell = grid[y * self.cols + x]
                    _, b = _cell_colors(cell, self.palette_override)
                    end = x + 1
                    while end < self.cols and _cell_colors(grid[y * self.cols + end], self.palette_override)[1] == b:
                        end += 1
                    rows_bg.setdefault(b, []).append((x, y, end))
                    x = end
            cr.set_antialias(cairo.ANTIALIAS_NONE)
            for b, runs in rows_bg.items():
                cr.set_source_rgb(*_unit(b))
                for x, y, end in runs:
                    cr.rectangle(xs[x], ys[y], xs[end] - xs[x], ys[y + 1] - ys[y])
                cr.fill()
            cr.set_antialias(cairo.ANTIALIAS_DEFAULT)

            current_font = None
            current_color = None
            shades = {"\u2588": 1.0, "\u2593": 0.75, "\u2592": 0.5, "\u2591": 0.25}
            borders = {
                "\u2500": "lr", "\u2502": "ud", "\u250c": "rd",
                "\u2510": "ld", "\u2514": "ru", "\u2518": "lu",
            }
            for y in range(self.rows):
                top, bot = ys[y], ys[y + 1]
                row = y * self.cols
                for x in range(self.cols):
                    cell = grid[row + x]
                    glyph = cell[0]
                    if glyph == " " or glyph == "":
                        flags = _style(cell)
                        if not flags & UNDERLINE:
                            continue
                    flags = _style(cell)
                    f, _ = _cell_colors(cell, self.palette_override)
                    if f != current_color:
                        cr.set_source_rgb(*_unit(f))
                        current_color = f
                    left, right = xs[x], xs[x + 1]
                    if glyph in shades:
                        alpha = shades[glyph]
                        cr.set_source_rgba(*_unit(f), alpha)
                        cr.set_antialias(cairo.ANTIALIAS_NONE)
                        cr.rectangle(left, top, right - left, bot - top)
                        cr.fill()
                        cr.set_antialias(cairo.ANTIALIAS_DEFAULT)
                        current_color = None
                    elif glyph in borders:
                        mx = math.floor((left + right) / 2) + 0.5
                        my = math.floor((top + bot) / 2) + 0.5
                        cr.set_line_width(max(1.0, round(scale)))
                        d = borders[glyph]
                        cr.move_to(left if "l" in d else mx, my)
                        cr.line_to(right if "r" in d else mx, my)
                        cr.move_to(mx, top if "u" in d else my)
                        cr.line_to(mx, bot if "d" in d else my)
                        cr.stroke()
                    elif glyph.strip():
                        small_clock_cell = (
                            ch < 12
                            and any(sx <= x < sx + sw and sy <= y < sy + sh
                                    for sx, sy, sw, sh in self._small_clock_parts)
                        )
                        font = (bool(flags & BOLD) or small_clock_cell, bool(flags & ITALIC))
                        if font != current_font:
                            cr.select_font_face(
                                "monospace",
                                cairo.FONT_SLANT_ITALIC if font[1] else cairo.FONT_SLANT_NORMAL,
                                cairo.FONT_WEIGHT_BOLD if font[0] else cairo.FONT_WEIGHT_NORMAL,
                            )
                            cr.set_font_size(FONT_SIZE * self.font_scale * scale)
                            current_font = font
                        cr.move_to(left, top + self.ascent * scale)
                        cr.show_text(glyph)
                    if flags & UNDERLINE:
                        cr.set_source_rgb(*_unit(f))
                        current_color = f
                        thickness = max(1, round(scale))
                        cr.rectangle(left, bot - thickness - 1, right - left, thickness)
                        cr.fill()

            if highlight is not None:
                self.paint_highlight(cr, highlight, width, height, regions=regions)
        finally:
            cr.restore()

    def surface(self, width=None, height=None, highlight=None):
        if width is None or height is None:
            width, height = self.natural_size
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(width), int(height))
        self.render(cairo.Context(s), int(width), int(height), highlight)
        return s

    def save_png(self, path, width=None, height=None, highlight=None):
        s = self.surface(width, height, highlight)
        s.write_to_png(path)
        return s.get_width(), s.get_height()


def _clip(rect, w, h):
    x, y, rw, rh = rect
    x0, y0 = max(0, min(w, x)), max(0, min(h, y))
    x1, y1 = max(x0, min(w, x + rw)), max(y0, min(h, y + rh))
    return (x0, y0, x1 - x0, y1 - y0)


def _unit(rgb):
    return tuple(v / 255 for v in rgb)


def _style(cell):
    return cell[1] & 0xFF000000


def _cell_colors(cell, palette=None):
    key = (cell[1], cell[2], palette)
    cached = _COLOR_CACHE.get(key)
    if cached is not None:
        return cached
    fg, bg = cell[1], cell[2]
    f = rgb_of(fg, foreground=True, palette=palette)
    b = rgb_of(bg, foreground=False, palette=palette)
    if (fg ^ bg) & REVERSE:
        f, b = b, f
    if len(_COLOR_CACHE) > 4096:
        _COLOR_CACHE.clear()
    _COLOR_CACHE[key] = (f, b)
    return f, b


_COLOR_CACHE = {}
_FONT_METRICS_CACHE = {}


def _font_metrics(cell_width, cell_height):
    key = (cell_width, cell_height)
    cached = _FONT_METRICS_CACHE.get(key)
    if cached is not None:
        return cached
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
    cr = None
    try:
        cr = cairo.Context(surface)
        cr.select_font_face("monospace")
        cr.set_font_size(FONT_SIZE)
        ascent, descent, _height, _, _ = cr.font_extents()
        advance = cr.text_extents("M").x_advance or FONT_SIZE * 0.6
        # Scale the system monospace font so one character fills one fixed cell.
        font_scale = cell_width / advance
        glyph_h = (ascent + descent) * font_scale
        scaled_ascent = ascent * font_scale + (cell_height - glyph_h) / 2
    finally:
        cr = None
        surface.finish()
    _FONT_METRICS_CACHE[key] = (font_scale, scaled_ascent)
    return font_scale, scaled_ascent

# ly-ui/src/components/bigLabelLocales/{en,fa}.zig
BIG_CLOCK = {
    'en': {
        '0': '##### ##.## ##.## ##.## #####',
        '1': '...## ...## ...## ...## ...##',
        '2': '##### ...## ##### ##... #####',
        '3': '##### ...## ##### ...## #####',
        '4': '##.## ##.## ##### ...## ...##',
        '5': '##### ##... ##### ...## #####',
        '6': '##### ##... ##### ##.## #####',
        '7': '##### ...## ...## ...## ...##',
        '8': '##### ##.## ##### ##.## #####',
        '9': '##### ##.## ##### ...## #####',
        ':': '..... ..#.. ..... ..#.. .....',
        ' ': '..... ..... ..... ..... .....',
        'p': '##### ##.## ##### ##... ##...',
        'a': '##### ##.## ##### ##.## ##.##',
        'm': '##### #.#.# #.#.# #...# #...#',
    },
    'fa': {
        '0': '..... ..#.. .#.#. ..#.. .....',
        '1': '..#.. .##.. ..#.. ..#.. ..#..',
        '2': '.#.#. .###. .#... .#... .#...',
        '3': '#.#.# ##### #.... #.... #....',
        '4': '.#.## .##.. .#### .#... .#...',
        '5': '..##. .#..# #...# #.#.# .#.#.',
        '6': '.##.. .#..# ..#.. .#... #....',
        '7': '#...# #...# .#.#. .#.#. ..#..',
        '8': '...#. ..#.# ..#.# .#..# .#..#',
        '9': '.###. .#.#. .###. ...#. ...#.',
        'p': '..... ..... ..... ..... .....',
        'a': '..... ..... ..... ..... .....',
        'm': '..... ..... ..... ..... .....',
        ':': '..... ..#.. ..... ..#.. .....',
        ' ': '..... ..... ..... ..... .....',
    },
}


# ------------------------------------------------------------------------------ GTK widget
# GTK is imported only when the widget is first requested, so the PNG command and the
# renderer keep working without GTK.
MIN_FRAME_DELAY_MS = 16
MAX_FRAME_DELAY_MS = 1000
FLASH_MS = 1200


def __getattr__(name):
    if name == "LyPreviewWidget":
        cls = _make_widget_class()
        globals()[name] = cls
        return cls
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _make_widget_class():
    import time

    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    class LyPreviewWidget(Gtk.DrawingArea):
        """Shows a LyPreview scaled to the widget, keeping the console's aspect ratio.

        The animation runs on a GLib timer while the widget is mapped and visible and its
        toplevel window is active. It stops otherwise and starts again when both are true.
        """

        def __init__(self, settings=None, cols=PREVIEW_COLS, rows=PREVIEW_ROWS):
            super().__init__()
            self._time = time
            self._cols, self._rows = cols, rows
            self._settings = dict(settings or {})
            self.preview = LyPreview(self._settings, cols=cols, rows=rows)
            self._timer = None
            self._flash_timer = None
            self._flash_region = None
            self._flash_start = 0.0
            self._hover = None
            self._window = None
            self._active_handler = None
            self._destroyed = False
            self._has_drawn = False
            self.draws = 0  # number of draw calls, for tests
            self.set_size_request(320, 180)
            self.connect("draw", self._on_draw)
            # GTK3 on Wayland never sends map-event, so use map/unmap.
            self.connect("map", self._on_map_or_show)
            self.connect("unmap", self._on_unmap_or_hide)
            self.connect("unrealize", self._on_unrealize)
            self.connect("show", self._on_map_or_show)
            self.connect("hide", self._on_unmap_or_hide)
            self.connect("hierarchy-changed", self._on_hierarchy)
            self.connect("destroy", self._on_destroy)
            self._on_hierarchy(self, None)

        # ------------------------------------------------------------------ settings
        def set_settings(self, settings):
            """Show these in-memory settings. Nothing is written to disk."""
            if self._destroyed:
                return
            settings = dict(settings or {})
            if settings == self._settings:
                return
            try:
                preview = LyPreview(settings, cols=self._cols, rows=self._rows,
                                    seed=self.preview.seed)
            except ValueError:
                return
            # Start the new settings at their first frame instead of replaying every
            # earlier frame, which would stall the window on a large grid.
            preview.step()
            self._settings = settings
            self.preview = preview
            self._sync_timer()
            self._safe_queue_draw()

        def frame_delay_ms(self):
            try:
                delay = int(str(self.preview.settings["animation_frame_delay"]))
            except (TypeError, ValueError):
                delay = 5
            return max(MIN_FRAME_DELAY_MS, min(MAX_FRAME_DELAY_MS, delay))

        # ------------------------------------------------------------------ highlights
        def _ready_to_draw(self):
            if self._destroyed:
                return False
            if not self.get_realized() or not self.get_mapped() or not self.get_visible():
                return False
            win = self.get_window()
            if win is None or win.is_destroyed():
                return False
            alloc = self.get_allocation()
            return alloc.width > 0 and alloc.height > 0

        def _safe_queue_draw(self):
            if self._ready_to_draw():
                self.queue_draw()

        def flash(self, region):
            """Highlight a region briefly; it fades out over about 1.2 seconds."""
            if self._destroyed or region not in REGIONS:
                return
            self._flash_region = region
            self._flash_start = self._time.monotonic()
            if self._flash_timer is None and self._ready_to_draw():
                self._flash_timer = GLib.timeout_add(33, self._on_flash_tick)
            self._safe_queue_draw()

        def set_hover(self, region):
            """Keep a region highlighted while its setting row is hovered or focused."""
            if self._destroyed:
                return
            if region is not None and region not in REGIONS:
                region = None
            if region != self._hover:
                self._hover = region
                self._safe_queue_draw()

        def _on_flash_tick(self):
            if self._destroyed or self._flash_region is None or not self._ready_to_draw():
                self._flash_timer = None
                return False
            if (self._time.monotonic() - self._flash_start) * 1000 >= FLASH_MS:
                self._flash_region = None
                self._flash_timer = None
                self._safe_queue_draw()
                return False
            self._safe_queue_draw()
            return True

        def _paint_region(self, cr, region, alpha, width, height):
            self.preview.paint_highlight(cr, region, width, height, opacity=alpha)

        # ------------------------------------------------------------------ animation timer
        def _disconnect_window(self):
            if self._window is not None and self._active_handler is not None:
                if self._window.handler_is_connected(self._active_handler):
                    self._window.disconnect(self._active_handler)
            self._window = None
            self._active_handler = None

        def _on_hierarchy(self, _widget, _previous):
            if self._destroyed:
                self._disconnect_window()
                return
            top = self.get_toplevel()
            window = top if isinstance(top, Gtk.Window) else None
            if window is self._window:
                return
            self._disconnect_window()
            self._window = window
            if window is not None:
                self._active_handler = window.connect("notify::is-active",
                                                      self._on_active_changed)
            self._sync_timer()

        def _on_map_or_show(self, *_args):
            self._sync_timer()

        def _on_unmap_or_hide(self, *_args):
            self._stop_timer()
            self._remove_source("_flash_timer")

        def _on_unrealize(self, *_args):
            self._has_drawn = False
            self._stop_timer()
            self._remove_source("_flash_timer")

        def _on_active_changed(self, *_args):
            self._sync_timer()

        def animation_should_run(self):
            if not self._has_drawn or not self._ready_to_draw():
                return False
            if self._window is not None and not self._window.is_active():
                return False
            if self.preview.animation in ("none", "dur_file"):
                return False
            return bool(self.preview.animate)

        def _sync_timer(self):
            if self._destroyed:
                self._stop_timer()
                return
            if self.animation_should_run():
                if self._timer is None:
                    self._timer = GLib.timeout_add(self.frame_delay_ms(), self._on_tick)
            elif self._timer is not None:
                self._stop_timer()
            else:
                self._stop_timer()

        def _remove_source(self, attr):
            src = getattr(self, attr, None)
            setattr(self, attr, None)
            if src is not None:
                GLib.source_remove(src)

        def _stop_timer(self):
            self._remove_source("_timer")

        def _on_tick(self):
            self._timer = None
            if not self.animation_should_run():
                return False
            start = self._time.monotonic()
            self.preview.step()
            self._safe_queue_draw()
            if not self.preview.animate:
                return False
            # Schedule the next frame only now, and leave at least one frame delay of idle
            # time, so a slow frame can never keep the main loop busy.
            spent = int((self._time.monotonic() - start) * 1000)
            delay = max(self.frame_delay_ms(), spent)
            if self.animation_should_run():
                self._timer = GLib.timeout_add(delay, self._on_tick)
            return False

        def _on_destroy(self, *_args):
            self._destroyed = True
            self._has_drawn = False
            self._stop_timer()
            self._remove_source("_flash_timer")
            self._disconnect_window()

        @property
        def timer_running(self):
            return self._timer is not None

        # ------------------------------------------------------------------ drawing
        def _on_draw(self, _widget, cr):
            if cr is None or not self._ready_to_draw():
                return False
            alloc = self.get_allocation()
            width, height = alloc.width, alloc.height
            if width <= 0 or height <= 0:
                return False
            self._has_drawn = True
            self.draws += 1
            self.preview.render(cr, width, height)
            if self._hover is not None:
                self._paint_region(cr, self._hover, 1.0, width, height)
            if self._flash_region is not None:
                elapsed = (self._time.monotonic() - self._flash_start) * 1000
                alpha = max(0.0, 1.0 - elapsed / FLASH_MS)
                if alpha > 0:
                    self._paint_region(cr, self._flash_region, alpha, width, height)
                    if self._flash_timer is None:
                        self._flash_timer = GLib.timeout_add(33, self._on_flash_tick)
                else:
                    self._flash_region = None
            if self._timer is None and self.animation_should_run():
                self._sync_timer()
            return False

    return LyPreviewWidget
