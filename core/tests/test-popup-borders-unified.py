#!/usr/bin/env python3
"""Static checks: every floating popup uses the shared window-matching border."""
import ast
from pathlib import Path
import re
import unittest

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / "desktops" / "shared"
HYPR = SHARED / "hypr"
VISUALS = (HYPR / "visuals.lua").read_text()

POPUPS = {
    "hypr/app-launcher.py": ("build_launcher_css", ".demiarch-launcher .launcher-frame"),
    "hypr/demiarch_menu.py": ("build_menu_css", ".demiarch-menu-frame"),
    "hypr/demiarch-updater.py": ("_apply_css", ".demiarch-updater-frame"),
    "waybar/appmenu.py": ("_show_popup", "menu"),
}
ANCHORS = "center|northwest|northeast|southwest|southeast|north|south|west|east"


def read(rel):
    return (SHARED / rel).read_text()


def function(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == name:
                return node
    raise AssertionError("missing " + name)


def strings(node):
    return [
        n.value
        for n in ast.walk(node)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]


def call_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def calls(node, name):
    return [
        n for n in ast.walk(node)
        if isinstance(n, ast.Call) and call_name(n.func) == name
    ]


def normalized(text):
    return text.replace("{{", "{").replace("}}", "}")


def frame_rules(source, selector):
    """Yield (selector, body) for CSS rules that style the popup frame itself."""
    rules = []
    for text in strings(ast.parse(source)):
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", normalized(text)):
            sel = re.sub(r"/\*.*?\*/", "", sel, flags=re.S).strip()
            for part in sel.split(","):
                part = part.strip()
                base = selector.split()[-1]
                last = part.split()[-1] if part else ""
                if not last:
                    continue
                if base == "menu":
                    matches = last == "menu" or last.startswith("menu.")
                else:
                    matches = re.match(re.escape(base) + r"(?:[.:\[]|$)", last) is not None
                if matches:
                    rules.append((part, body))
    return rules


class UnifiedPopupBorders(unittest.TestCase):
    def assert_no_overrides(self, source, selector):
        for sel, body in frame_rules(source, selector):
            with self.subTest(selector=sel):
                self.assertNotRegex(
                    body,
                    r"(?:^|[;\s])(?:border(?:-(?:width|color|style|radius))?"
                    r"|border-(?:top|bottom|left|right)(?:-[a-z]+)*)\s*:",
                    sel + " overrides the shared popup border",
                )
                self.assertNotRegex(sel, r"\.(?:" + ANCHORS + r")\b")
                self.assertNotRegex(body, r"\b(?:2px|10px)\b.*solid")

    def test_shared_defaults_match_windows(self):
        self.assertRegex(VISUALS, r"\bborder_size\s*=\s*3\s*,")
        self.assertRegex(VISUALS, r"\brounding\s*=\s*7\s*,")
        gtk = read("hypr/demiarch_gtk.py")
        tree = ast.parse(gtk)
        settings = ast.get_source_segment(gtk, function(tree, "tooltip_border_settings"))
        for key in (
            '"general:border_size"',
            '"decoration:rounding"',
            '_visuals_lua_number("general", "border_size"',
            '_visuals_lua_number("decoration", "rounding"',
            'active_border_css_color(saved.get("general:col.active_border"))',
        ):
            self.assertIn(key, settings)
        popup = ast.get_source_segment(gtk, function(tree, "popup_border_css"))
        self.assertIn('color = s.get("color") or primary', popup)
        self.assertIn('"  border: " + w_px + "px solid " + color', popup)
        self.assertIn('"  border-radius: " + r_px + "px;\\n"', popup)

    def test_popups_use_shared_helper(self):
        for rel, (builder, selector) in POPUPS.items():
            with self.subTest(file=rel):
                source = read(rel)
                node = function(ast.parse(source), builder)
                found = []
                for call in calls(node, "popup_border_css"):
                    kw = {k.arg: k.value for k in call.keywords}
                    if "selectors" in kw and selector in ast.literal_eval(kw["selectors"]):
                        found.append(kw)
                self.assertEqual(len(found), 1, rel + " must use popup_border_css()")
                kw = found[0]
                self.assertIn("settings", kw)
                self.assertIsInstance(kw["settings"], ast.Call)
                self.assertEqual(call_name(kw["settings"].func), "tooltip_border_settings")
                self.assertIn("primary", kw)
                self.assertEqual(ast.literal_eval(kw["primary"].slice), "primary")

    def test_no_per_anchor_or_hardcoded_popup_borders(self):
        for rel, (_builder, selector) in POPUPS.items():
            with self.subTest(file=rel):
                source = read(rel)
                self.assert_no_overrides(source, selector)
                for text in strings(ast.parse(source)):
                    flat = normalized(text)
                    self.assertNotRegex(
                        flat,
                        r"border(?:-width|-radius|-style|-color)?\s*:\s*[^;]*\b(?:2px|10px)\b",
                    )
                self.assertNotIn("CORNER_BIG", source)

    def test_launcher_geometry_is_complete_for_every_anchor(self):
        source = read("hypr/app-launcher.py")
        node = function(ast.parse(source), "frame_geometry_for_anchor")
        self.assertEqual(len(calls(node, "tooltip_border_settings")), 1)
        returns = [n for n in ast.walk(node) if isinstance(n, ast.Return)]
        self.assertEqual(len(returns), 1)
        edges = returns[0].value.elts[1]
        self.assertIsInstance(edges, ast.Dict)
        self.assertEqual(
            {
                ast.literal_eval(k): ast.literal_eval(v)
                for k, v in zip(edges.keys, edges.values)
            },
            {"top": True, "right": True, "bottom": True, "left": True},
        )
        radii = returns[0].value.elts[0]
        self.assertEqual([ast.unparse(e) for e in radii.elts], ["radius"] * 4)

    def test_corner_panels_use_shared_helper(self):
        gtk = read("hypr/demiarch_gtk.py")
        tree = ast.parse(gtk)
        corner = ast.get_source_segment(gtk, function(tree, "CornerPanelWindow"))
        self.assertIn('style(self, "demiarch-panel"', corner)
        self.assertIn('style(frame, "demiarch-panel-frame"', corner)
        sheet = function(tree, "stylesheet")
        shared = calls(sheet, "popup_border_css")
        self.assertEqual(len(shared), 1)
        kw = {k.arg: k.value for k in shared[0].keywords}
        self.assertEqual(ast.literal_eval(kw["primary"].slice), "primary")
        settings = ast.unparse(kw["settings"])
        assignments = [
            n for n in ast.walk(sheet)
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == settings for t in n.targets)
        ]
        self.assertEqual(len(assignments), 1)
        self.assertEqual(call_name(assignments[0].value.func), "tooltip_border_settings")
        self.assertTrue(calls(function(tree, "init"), "stylesheet"))
        self.assert_no_overrides(gtk, ".demiarch-panel-frame")
        self.assert_no_overrides(gtk, ".demiarch-calendar")
        self.assert_no_overrides(corner, ".demiarch-panel-frame")
        self.assertIn(".demiarch-panel-frame, .demiarch-calendar", gtk)

    def test_popups_keep_space_around_screen_edges(self):
        gtk = read("hypr/demiarch_gtk.py")
        match = re.search(r"^PANEL_CORNER_GAP\s*=\s*(\d+)", gtk, re.M)
        self.assertIsNotNone(match)
        self.assertGreater(int(match.group(1)), 0)
        rules = (HYPR / "rules.lua").read_text()
        panel = rules[rules.index('name = "bar-corner-panel"'):]
        panel = panel[:panel.index("})")]
        # GTK draws the only border, so the compositor must not add a second one.
        self.assertRegex(panel, r"border_size\s*=\s*0")

    def test_hyprbars_keep_border_above_title_bar(self):
        mode = (HYPR / "mode-common.lua").read_text()
        lines = [line.split("--", 1)[0] for line in mode.splitlines()]
        values = re.findall(
            r"\bbar_precedence_over_border\s*=\s*([A-Za-z0-9_]+)", "\n".join(lines)
        )
        self.assertGreaterEqual(len(values), 1)
        self.assertEqual(set(values), {"true"})
        enabled = mode[mode.index("if hyprbars_enabled then"):]
        enabled = enabled[:enabled.index("} } })")]
        self.assertRegex(enabled, r"bar_precedence_over_border\s*=\s*true")


    def test_popups_inset_border_inside_window_surface(self):
        gtk = read("hypr/demiarch_gtk.py")
        match = re.search(r"^POPUP_BORDER_INSET_PX\s*=\s*(\d+)", gtk, re.M)
        self.assertIsNotNone(match)
        self.assertGreater(int(match.group(1)), 0)

        tree = ast.parse(gtk)
        popup = ast.get_source_segment(gtk, function(tree, "popup_border_css"))
        self.assertIn("inset=POPUP_BORDER_INSET_PX", popup)
        self.assertIn('"  margin: " + _css_px(inset_px) + "px;\\n"', popup)
        self.assertEqual(popup.count("+ margin_line +"), 2)

        corner = ast.get_source_segment(gtk, function(tree, "CornerPanelWindow"))
        self.assertIn("popup_outer_pad()", corner)

        cal = read("hypr/calendar-panel.py")
        self.assertIn("popup_outer_pad", cal)

        for rel, (builder, selector) in POPUPS.items():
            with self.subTest(file=rel):
                source = read(rel)
                node = function(ast.parse(source), builder)
                for call in calls(node, "popup_border_css"):
                    kw = {k.arg: k.value for k in call.keywords}
                    self.assertNotIn("inset", kw, rel + " must use shared POPUP_BORDER_INSET_PX")
                for sel, body in frame_rules(source, selector):
                    self.assertNotRegex(
                        body,
                        r"(?:^|[;\s])margin(?:-(?:top|bottom|left|right))?\s*:",
                        sel + " overrides the shared popup border inset",
                    )

        updater = read("hypr/demiarch-updater.py")
        sync = ast.get_source_segment(
            updater, function(ast.parse(updater), "_sync_window_geometry")
        )
        self.assertIn("POPUP_BORDER_INSET_PX", sync)
        self.assertIn("self.win.get_preferred_height_for_width(target_w)", sync)

if __name__ == "__main__":
    unittest.main()
