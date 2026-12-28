#!/usr/bin/env python3
"""Matugen templates use standard Material Design 3 roles (demiArch #576).

The templates were written for scheme-tonal-spot and borrowed fixed and inverse roles as
stand-ins: on_secondary_fixed as a dark background (Ghostty, kitty, Brave, Neovim, Spotify,
Vesktop), primary_fixed as light text and hover colors, and inverse_primary as muted text
and selection colors. With scheme-fruit-salad as the default, and the other schemes, those
roles no longer line up with the surfaces and text they stood in for.

This test:
- checks every template in core/desktops/shared/matugen/templates/ only names real MD3
  roles, and that only the full-palette dumps (_base.conf, hyprland.lua, steam.css) name
  fixed or inverse roles;
- checks the specific mappings: terminal, Brave, Neovim, Spotify and Vesktop backgrounds
  use surface, and Neovim and Vesktop text uses on_surface / on_* roles;
- renders every template with a stand-in palette (matugen is not needed) and checks the
  output has no leftover template syntax and is syntactically valid for its format
  (Lua compiled with luac, CSS/SVG structure, INI, hex colors, config lines);
- checks the fallback files shown until matugen first runs carry the same roles as the
  templates.

  python3 core/tests/test-matugen-md3-roles-576.py
"""
import configparser
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.dom.minidom

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
TEMPLATES = os.path.join(CORE, "desktops", "shared", "matugen", "templates")

MD3_ROLES = {
    "primary", "on_primary", "primary_container", "on_primary_container",
    "secondary", "on_secondary", "secondary_container", "on_secondary_container",
    "tertiary", "on_tertiary", "tertiary_container", "on_tertiary_container",
    "error", "on_error", "error_container", "on_error_container",
    "surface", "on_surface", "surface_variant", "on_surface_variant",
    "surface_dim", "surface_bright",
    "surface_container_lowest", "surface_container_low", "surface_container",
    "surface_container_high", "surface_container_highest",
    "outline", "outline_variant", "shadow", "scrim",
    "inverse_surface", "inverse_on_surface", "inverse_primary",
    "surface_tint", "background", "on_background", "source_color",
}
for _fam in ("primary", "secondary", "tertiary"):
    MD3_ROLES |= {f"{_fam}_fixed", f"{_fam}_fixed_dim",
                  f"on_{_fam}_fixed", f"on_{_fam}_fixed_variant"}

# Templates that write the whole palette out by name, for other programs to look up.
PALETTE_DUMPS = {"_base.conf", "hyprland.lua", "steam.css"}

FIXED_OR_INVERSE = re.compile(r"^(?:(?:primary|secondary|tertiary)_fixed(?:_dim)?"
                              r"|on_(?:primary|secondary|tertiary)_fixed(?:_variant)?"
                              r"|inverse_.*)$")

COLOR_REF = re.compile(r"\{\{\s*colors\.([a-z_0-9]+)\.default\.([a-z_]+)\s*\}\}")
LOOP = re.compile(r"<\*\s*for\s+name,\s*value\s+in\s+colors\s*\*>(.*?)<\*\s*endfor\s*\*>",
                  re.S)


def templates():
    return sorted(f for f in os.listdir(TEMPLATES) if os.path.isfile(os.path.join(TEMPLATES, f)))


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def roles_in(text):
    return [m.group(1) for m in COLOR_REF.finditer(text)]


def palette():
    """A distinct, valid color per role, so a rendered value can be traced to its role."""
    pal = {}
    for i, role in enumerate(sorted(MD3_ROLES)):
        pal[role] = (0x102030 + i * 0x010101) & 0xFFFFFF
    return pal


PALETTE = palette()


def fmt(role, kind):
    v = PALETTE[role]
    if kind == "hex":
        return "#%06x" % v
    if kind == "hex_stripped":
        return "%06x" % v
    if kind == "rgb":
        return "rgb(%d, %d, %d)" % (v >> 16, (v >> 8) & 255, v & 255)
    raise ValueError(f"unknown color format {kind}")


def render(text):
    def loop(m):
        body = m.group(1)
        out = []
        for role in sorted(PALETTE):
            piece = body.replace("{{name | replace: \"_\", \"-\" }}", role.replace("_", "-"))
            piece = piece.replace("{{name}}", role)
            piece = re.sub(r"\{\{\s*value\.default\.([a-z_]+)\s*\}\}",
                           lambda mm, role=role: fmt(role, mm.group(1)), piece)
            out.append(piece)
        return "".join(out)

    text = LOOP.sub(loop, text)
    text = text.replace("{{image}}", "/tmp/wallpaper.png")
    text = COLOR_REF.sub(lambda m: fmt(m.group(1), m.group(2)), text)
    return text


def strip_css_comments(text):
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


class RoleTests(unittest.TestCase):
    def test_every_template_names_real_md3_roles(self):
        self.assertTrue(templates(), "no templates found")
        for name in templates():
            for role in roles_in(read(os.path.join(TEMPLATES, name))):
                self.assertIn(role, MD3_ROLES, f"{name}: unknown color role {role}")

    def test_fixed_and_inverse_roles_only_in_palette_dumps(self):
        for name in templates():
            if name in PALETTE_DUMPS:
                continue
            bad = sorted({r for r in roles_in(read(os.path.join(TEMPLATES, name)))
                          if FIXED_OR_INVERSE.match(r)})
            self.assertEqual(bad, [], f"{name}: fixed/inverse role workaround(s): {bad}")

    def test_palette_dumps_still_list_every_role(self):
        base = set(roles_in(read(os.path.join(TEMPLATES, "_base.conf"))))
        self.assertIn("on_secondary_fixed", base)
        self.assertIn("surface", base)
        self.assertGreaterEqual(len(base), 45)
        for name in ("hyprland.lua", "steam.css"):
            self.assertRegex(read(os.path.join(TEMPLATES, name)), r"for\s+name,\s*value\s+in\s+colors")

    def test_backgrounds_use_surface(self):
        t = lambda n: read(os.path.join(TEMPLATES, n))
        self.assertRegex(t("ghostty.conf"), r"(?m)^background = \{\{colors\.surface\.default\.hex\}\}$")
        self.assertRegex(t("kitty.conf"), r"(?m)^background \{\{colors\.surface\.default\.hex\}\}$")
        self.assertEqual(t("brave.txt").strip(), "{{colors.surface.default.hex}}")
        self.assertIn("base00 = '{{colors.surface.default.hex}}'", t("neovim.lua"))
        self.assertRegex(t("spicetify.ini"), r"(?m)^main\s+= \{\{colors\.surface\.default\.hex_stripped\}\}$")
        self.assertIn("--bg-4: {{colors.surface.default.hex}};", t("vesktop.css"))

    def test_neovim_uses_surface_and_on_roles(self):
        nv = read(os.path.join(TEMPLATES, "neovim.lua"))
        expected = {
            "base00": "surface", "base01": "surface_container", "base02": "surface_container_high",
            "base03": "outline", "base04": "on_surface_variant", "base05": "on_surface",
        }
        for key, role in expected.items():
            self.assertIn(f"{key} = '{{{{colors.{role}.default.hex}}}}'", nv)
        self.assertRegex(nv, r"'Visual', \{\s*bg = '\{\{colors\.primary_container\.default\.hex\}\}',"
                             r"\s*fg = '\{\{colors\.on_primary_container\.default\.hex\}\}',")

    def test_vesktop_and_spicetify_use_standard_roles(self):
        vs = read(os.path.join(TEMPLATES, "vesktop.css"))
        for var in ("text-1", "text-2", "text-3"):
            self.assertIn(f"--{var}: {{{{colors.on_surface.default.hex}}}};", vs)
        self.assertIn("--text-0: {{colors.on_primary.default.hex}};", vs)
        self.assertIn("--text-5: {{colors.on_surface_variant.default.hex}};", vs)
        self.assertIn("--bg-1: {{colors.surface_container_highest.default.hex}};", vs)
        sp = read(os.path.join(TEMPLATES, "spicetify.ini"))
        self.assertRegex(sp, r"(?m)^button-active\s+= \{\{colors\.primary\.default\.hex_stripped\}\}$")

    def test_audited_consumers_use_standard_roles(self):
        visuals = read(os.path.join(CORE, "desktops", "shared", "hypr", "visuals.lua"))
        used = set(re.findall(r"\bm_([a-z_0-9]+)\b", visuals))
        self.assertTrue(used)
        for role in used:
            self.assertIn(role, MD3_ROLES, f"visuals.lua: m_{role}")
            self.assertIsNone(FIXED_OR_INVERSE.match(role), f"visuals.lua: m_{role}")
        for name in ("waybar.css", "swaync.css", "gtk.css", "gtk-3.css", "btop.theme", "steam.css"):
            for role in roles_in(read(os.path.join(TEMPLATES, name))):
                self.assertIsNone(FIXED_OR_INVERSE.match(role), f"{name}: {role}")


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = {n: render(read(os.path.join(TEMPLATES, n))) for n in templates()}
        cls.tmp = tempfile.mkdtemp(prefix="matugen-md3-576-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_no_leftover_template_syntax(self):
        for name, text in self.out.items():
            self.assertNotIn("{{", text, name)
            self.assertNotIn("<*", text, name)
            self.assertNotRegex(text, r"\{\{|\}\}", name)

    def test_lua_outputs_compile(self):
        luac = shutil.which("luac") or shutil.which("luac5.4") or shutil.which("lua")
        self.assertIsNotNone(luac, "luac is needed to compile the Lua output")
        for name in ("hyprland.lua", "neovim.lua"):
            path = os.path.join(self.tmp, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self.out[name])
            cmd = [luac, "-p", path] if "luac" in os.path.basename(luac) else [luac, "-e",
                   f"assert(loadfile({path!r}))"]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{name}: {res.stderr}")
        hypr = self.out["hyprland.lua"]
        names = set(re.findall(r"(?m)^\s*m_([a-z_0-9]+) = \"rgba\([0-9a-f]{8}\)\"$", hypr))
        self.assertEqual(names, set(PALETTE), "hyprland.lua should write every role")

    def test_css_outputs_are_balanced(self):
        for name in ("gtk.css", "gtk-3.css", "swaync.css", "waybar.css", "vesktop.css", "steam.css"):
            css = strip_css_comments(self.out[name])
            self.assertEqual(css.count("{"), css.count("}"), f"{name}: unbalanced braces")
            self.assertEqual(css.count("("), css.count(")"), f"{name}: unbalanced parentheses")
            for decl in re.findall(r"(--[a-z0-9-]+|@[a-z-]+ [a-z_]+)\s*:?\s*([^;{}]*);", css):
                self.assertTrue(decl[1].strip(), f"{name}: empty value for {decl[0]}")
        steam = self.out["steam.css"]
        self.assertEqual(len(re.findall(r"--md-sys-color-[a-z-]+: rgb\(", steam)), len(PALETTE))

    def test_svg_output_parses(self):
        doc = xml.dom.minidom.parseString(self.out["mark.svg"].encode())
        fill = doc.getElementsByTagName("path")[0].getAttribute("fill")
        self.assertRegex(fill, r"^#[0-9a-f]{6}$")

    def test_ini_and_theme_outputs(self):
        cp = configparser.ConfigParser()
        cp.read_string(self.out["spicetify.ini"])
        self.assertIn("matugen", cp.sections())
        for key, value in cp["matugen"].items():
            self.assertRegex(value, r"^[0-9a-f]{6}$", f"spicetify {key}")
        self.assertEqual(cp["matugen"]["main"], "%06x" % PALETTE["surface"])
        btop = self.out["btop.theme"]
        keys = re.findall(r'(?m)^theme\[([a-z_]+)\]="([^"]*)"$', btop)
        self.assertGreater(len(keys), 20)
        for key, value in keys:
            if value:
                self.assertRegex(value, r"^#[0-9a-f]{6}$", f"btop {key}")

    def test_config_line_outputs(self):
        self.assertRegex(self.out["brave.txt"].strip(), r"^#[0-9a-f]{6}$")
        self.assertEqual(self.out["brave.txt"].strip(), "#%06x" % PALETTE["surface"])
        for name, sep in (("ghostty.conf", "="), ("kitty.conf", " ")):
            for line in self.out[name].splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                self.assertIn(sep, line, f"{name}: {line}")
            self.assertIn("#%06x" % PALETTE["surface"], self.out[name])
        self.assertRegex(self.out["hyprtoolkit.conf"], r"(?m)^\s*accent = rgba\([0-9a-f]{8}\)$")
        for line in self.out["_base.conf"].splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            self.assertRegex(line, r"^\s*#[0-9a-f]{6} = [a-z_0-9]+\s*$", line)

    def test_fallback_files_follow_the_templates(self):
        nvim = read(os.path.join(CORE, "packages", "nvim", "matugen-theme.lua"))
        for old in ("#271624", "#804d79"):
            self.assertNotIn(old, nvim, "Neovim fallback still has the old workaround colors")
        self.assertIn("base00 = '#171216'", nvim)   # surface
        self.assertIn("base05 = '#ecdfe5'", nvim)   # on_surface
        vesktop = read(os.path.join(CORE, "desktops", "shared", "vesktop", "themes",
                                    "midnight-discord.css"))
        self.assertIn("--bg-4: #171216;", vesktop)  # surface
        self.assertIn("--text-3: #ecdfe5;", vesktop)  # on_surface
        for old in ("#271624", "#804d79", "#ffd7f4"):
            self.assertNotIn(old, vesktop, "Vesktop fallback still has the old workaround colors")
        spice = read(os.path.join(CORE, "desktops", "shared", "spicetify", "Themes", "demiarch",
                                  "color.ini"))
        self.assertRegex(spice, r"(?m)^main\s+= 131318$")  # surface of the first palette
        button = re.search(r"(?m)^button\s+= ([0-9a-f]{6})$", spice).group(1)
        active = re.search(r"(?m)^button-active\s+= ([0-9a-f]{6})$", spice).group(1)
        self.assertEqual(button, active)


if __name__ == "__main__":
    unittest.main(verbosity=2)
