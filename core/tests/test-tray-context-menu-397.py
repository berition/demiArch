#!/usr/bin/env python3
"""Regression tests for tray right-click context menus (demiArch #397).

Right-clicking a StatusNotifierItem used to pop up a DbusmenuGtk3 Gtk.Menu with
popup_at_pointer() straight away. That menu was still empty while the async GetLayout
call was in flight, and as an xdg_popup of the 44px gtk-layer-shell bar it showed up as a
tiny, clipped, unstyled box. The bar now reads com.canonical.dbusmenu over Gio, waits for
AboutToShow + GetLayout, and shows the populated menu in its own layer-shell window placed
just outside the bar.

Pure layout/placement checks run anywhere. The GTK checks run the real bar under Xvfb on a
private session bus with a fake tray item and dbusmenu server. gtk-layer-shell is not
available on Xvfb, so the menu falls back to a plain positioned window there; live
Hyprland/Wayland placement is not covered.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
BAR_PY = os.path.join(REPO, "desktops", "shared", "hypr", "demiarch-bar.py")


def load_bar_module():
    spec = importlib.util.spec_from_file_location("demiarch_bar", BAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar_module()


class TestDbusmenuLayoutParsing(unittest.TestCase):
    def test_labels_strip_mnemonic_underscores(self):
        self.assertEqual(bar.dbusmenu_label_text("_Open"), "Open")
        self.assertEqual(bar.dbusmenu_label_text("Save __As"), "Save _As")
        self.assertEqual(bar.dbusmenu_label_text(""), "")

    def test_layout_items_separators_toggles_disabled_hidden_and_submenus(self):
        layout = (0, {}, [
            (1, {"label": "_Show"}, []),
            (2, {"type": "separator"}, []),
            (3, {"label": "Off", "enabled": False}, []),
            (4, {"label": "Hidden", "visible": False}, []),
            (5, {"label": "Notify", "toggle-type": "checkmark", "toggle-state": 1}, []),
            (6, {"label": "Low", "toggle-type": "radio", "toggle-state": 0}, []),
            (7, {"label": "More", "children-display": "submenu"}, [
                (8, {"label": "Sub"}, []),
            ]),
        ])
        root = bar.parse_dbusmenu_layout(layout)
        self.assertTrue(bar.dbusmenu_has_entries(root))
        labels = [c["label"] for c in root["children"]]
        self.assertEqual(labels, ["Show", "", "Off", "Notify", "Low", "More"])
        by_id = {c["id"]: c for c in root["children"]}
        self.assertTrue(by_id[2]["separator"])
        self.assertFalse(by_id[3]["enabled"])
        self.assertEqual((by_id[5]["toggle_type"], by_id[5]["toggle_state"]), ("checkmark", 1))
        self.assertEqual(by_id[6]["toggle_type"], "radio")
        self.assertTrue(by_id[7]["submenu"])
        self.assertEqual([c["label"] for c in by_id[7]["children"]], ["Sub"])

    def test_empty_layout_has_no_entries(self):
        self.assertFalse(bar.dbusmenu_has_entries(bar.parse_dbusmenu_layout((0, {}, []))))
        self.assertFalse(bar.dbusmenu_has_entries(None))
        hidden_only = bar.parse_dbusmenu_layout((0, {}, [(1, {"label": "x", "visible": False}, [])]))
        self.assertFalse(bar.dbusmenu_has_entries(hidden_only))


class TestTrayMenuPlacement(unittest.TestCase):
    MON = (0, 0, 1920, 1080)

    def test_bottom_bar_menu_opens_above_the_bar_at_full_height(self):
        p = bar.compute_tray_menu_placement((1700, 1040, 22, 22), 208, 169, self.MON, bar_height=44)
        self.assertEqual(p["bar_edge"], "bottom")
        self.assertEqual(p["margin_bar"], 44 + bar.TRAY_MENU_GAP)
        self.assertEqual(p["y"] + p["height"], 1080 - 44 - bar.TRAY_MENU_GAP)
        self.assertEqual(p["height"], 169)
        self.assertEqual(p["x"], 1700)
        self.assertGreater(p["height"], 44)

    def test_menu_is_kept_inside_the_monitor_at_the_right_edge(self):
        p = bar.compute_tray_menu_placement((1880, 1040, 22, 22), 300, 120, self.MON, bar_height=44)
        self.assertLessEqual(p["x"] + p["width"], 1920 - bar.TRAY_MENU_PAD)
        self.assertEqual(p["margin_left"], p["x"])

    def test_top_bar_menu_opens_below_the_bar(self):
        p = bar.compute_tray_menu_placement(
            (1700, 10, 22, 22), 200, 150, self.MON, bar_height=44, bar_edge="top"
        )
        self.assertEqual(p["bar_edge"], "top")
        self.assertEqual(p["y"], 44 + bar.TRAY_MENU_GAP)

    def test_tall_menu_is_capped_to_the_space_outside_the_bar(self):
        p = bar.compute_tray_menu_placement((100, 1040, 22, 22), 200, 5000, self.MON, bar_height=44)
        self.assertEqual(p["height"], p["max_height"])
        self.assertEqual(p["max_height"], 1080 - 44 - bar.TRAY_MENU_GAP - bar.TRAY_MENU_PAD)
        self.assertGreaterEqual(p["y"], 0)

    def test_monitor_offset_is_respected(self):
        p = bar.compute_tray_menu_placement((2000, 1040, 22, 22), 200, 100, (1920, 0, 1920, 1080))
        self.assertEqual(p["margin_left"], 2000 - 1920)
        self.assertEqual(p["x"], 2000)

    def test_submenu_opens_beside_parent_and_flips_left_at_the_edge(self):
        right = bar.compute_tray_submenu_placement((1400, 800, 200, 160), 860, 120, 60, self.MON)
        self.assertEqual(right["side"], "right")
        self.assertEqual(right["x"], 1600)
        self.assertEqual(right["y"], 860)
        left = bar.compute_tray_submenu_placement((1700, 800, 200, 160), 860, 120, 60, self.MON)
        self.assertEqual(left["side"], "left")
        self.assertEqual(left["x"], 1580)


class TestTrayMenuSource(unittest.TestCase):
    def test_no_gtk_menu_popup_and_layout_is_read_before_showing(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        self.assertNotIn("popup_at_pointer", src)
        self.assertNotIn("DbusmenuGtk3.Menu.new", src)
        self.assertIn('"AboutToShow"', src)
        self.assertIn('"GetLayout"', src)
        self.assertIn("demiarch-tray-menu", src)
        css = bar.build_bar_css(bar.DEFAULT_PALETTE)
        self.assertIn(".demiarch-tray-menu {", css)
        block = css[css.index(".demiarch-tray-menu {"):]
        self.assertIn("background-color: alpha(@container, 0.88);", block[:200])

    def test_tray_backdrop_leaves_bar_strips_clickable(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        idx = src.index("class TrayMenuBackdrop")
        block = src[idx:idx + 1800]
        self.assertIn("GtkLayerShell.set_exclusive_zone(self, 0)", block)
        self.assertNotIn("GtkLayerShell.set_exclusive_zone(self, -1)", block)
        self.assertEqual(bar.compute_tray_backdrop_margins({"auto_hide": False, "bar_height": 44}), (0, 0))
        self.assertEqual(
            bar.compute_tray_backdrop_margins({"auto_hide": True, "bar_height": 44, "show_top": True, "show_bottom": True}),
            (44, 44),
        )
        self.assertEqual(
            bar.compute_tray_backdrop_margins({"auto_hide": True, "bar_height": 48, "show_top": True, "show_bottom": False}),
            (48, 0),
        )


GTK_PROBE = r'''
import os, sys, time, importlib.util
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, Gio, GLib

spec = importlib.util.spec_from_file_location("demiarch_bar", os.environ["BAR_PY"])
bar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bar)

ITEM_XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Id" type="s" access="read"/>
<property name="Status" type="s" access="read"/>
<property name="Menu" type="o" access="read"/>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
</interface></node>"""
MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/><arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/><arg type="u" direction="in"/></method>
<signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface></node>"""

def node(i, children=(), **props):
    types = {"label": "s", "type": "s", "enabled": "b", "visible": "b", "toggle-type": "s",
             "toggle-state": "i", "children-display": "s", "icon-name": "s"}
    d = {k: GLib.Variant(types[k], v) for k, v in props.items()}
    return GLib.Variant("(ia{sv}av)", (i, d, list(children)))

FULL = (0, {}, [
    node(1, label="_Open"),
    node(2, type="separator"),
    node(3, label="Disabled", enabled=False),
    node(4, label="Notify", **{"toggle-type": "checkmark", "toggle-state": 1}),
    node(5, label="Low", **{"toggle-type": "radio", "toggle-state": 0}),
    node(6, [node(7, label="Sub A")], label="More", **{"children-display": "submenu"}),
    node(8, label="Quit the application now"),
])

log = []
state = {"menu": "/MenuBar", "layout": FULL, "delay_ms": 700}
conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
failures = []

def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        failures.append(msg)

def item_method(c, sender, path, iface, method, params, inv):
    log.append(("item", method))
    inv.return_value(None)

def item_get(c, sender, path, iface, prop):
    return {"Id": GLib.Variant("s", "probe"), "Status": GLib.Variant("s", "Active"),
            "Menu": GLib.Variant("o", state["menu"])}.get(prop)

def menu_method(c, sender, path, iface, method, params, inv):
    log.append(("menu", method, params.unpack()[0] if method != "Event" else params.unpack()[:2]))
    if method == "AboutToShow":
        inv.return_value(GLib.Variant("(b)", (False,)))
    elif method == "GetLayout":
        def reply():
            inv.return_value(GLib.Variant("(u(ia{sv}av))", (1, state["layout"])))
            return False
        GLib.timeout_add(state["delay_ms"], reply)
    else:
        inv.return_value(None)

Gio.bus_own_name_on_connection(conn, "org.example.Probe", Gio.BusNameOwnerFlags.NONE, None, None)
Gio.bus_own_name_on_connection(conn, "org.example.NoMenu", Gio.BusNameOwnerFlags.NONE, None, None)
item_iface = Gio.DBusNodeInfo.new_for_xml(ITEM_XML).interfaces[0]
conn.register_object("/StatusNotifierItem", item_iface, item_method, item_get, None)
conn.register_object("/NoMenu", item_iface, item_method,
                     lambda c, s, p, i, prop: {"Id": GLib.Variant("s", "nomenu"),
                                               "Status": GLib.Variant("s", "Active"),
                                               "Menu": GLib.Variant("o", "/")}.get(prop), None)
conn.register_object("/MenuBar", Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0], menu_method, None, None)

def pump(ms):
    end = time.monotonic() + ms / 1000.0
    ctx = GLib.MainContext.default()
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.005)

def walk(w, pred, out):
    if pred(w):
        out.append(w)
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            walk(c, pred, out)
    return out

def menu_windows():
    return [w for w in Gtk.Window.list_toplevels()
            if w.get_style_context().has_class("demiarch-tray-menu-window") and w.get_visible()]

def tray_items():
    out = []
    for t in Gtk.Window.list_toplevels():
        walk(t, lambda w: w.get_style_context().has_class("demiarch-tray-item"), out)
    return [w for w in out if w.get_mapped()]

def labels(w):
    return [x.get_text() for x in walk(w, lambda x: isinstance(x, Gtk.Label), [])]

def buttons(w):
    return walk(w, lambda x: isinstance(x, Gtk.Button), [])

def button_named(w, text):
    for b in buttons(w):
        if text in labels(b):
            return b
    return None

def right_click(ev):
    e = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
    e.window = ev.get_window()
    e.button = 3
    e.x, e.y = 5, 5
    ev.emit("button-press-event", e)

def register(path):
    conn.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
              "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
              GLib.Variant("(s)", (path,)), None, Gio.DBusCallFlags.NONE, 2000, None, None)

def checks():
    try:
        pump(400)
        register("org.example.Probe/StatusNotifierItem")
        pump(1500)
        items = tray_items()
        check(len(items) == 1, "fake tray item registered and shown (%d)" % len(items))
        item = items[0]

        # 1. Nothing is shown while the layout is still loading.
        right_click(item)
        pump(300)
        check(("menu", "AboutToShow", 0) in log, "AboutToShow(0) sent before GetLayout")
        check(len(menu_windows()) == 0, "no menu window mapped while GetLayout is pending")
        pump(1200)
        menus = menu_windows()
        check(len(menus) == 1, "menu shown after the layout arrived (%d)" % len(menus))
        menu = menus[0]
        w, h = menu.get_size()
        check(w >= 120 and h > 44, "menu is full size, not a tiny box (%dx%d)" % (w, h))
        text = labels(menu)
        for want in ("Open", "Disabled", "Notify", "Low", "More", "Quit the application now"):
            check(want in text, "menu shows %r" % want)
        check(len(walk(menu, lambda x: isinstance(x, Gtk.Separator), [])) == 1, "separator rendered")
        check(not button_named(menu, "Disabled").get_sensitive(), "disabled item is insensitive")
        check("\u2713" in text, "checked checkmark item shows its mark")
        bg = menu.get_child().get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
        want = tuple(int(bar.DEFAULT_PALETTE["container"][i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        check(all(abs(a - b) < 0.01 for a, b in zip((bg.red, bg.green, bg.blue), want)) and abs(bg.alpha - 0.88) < 0.01,
              "menu frame uses the theme container color (%.3f %.3f %.3f)" % (bg.red, bg.green, bg.blue))
        screen_h = menu.get_screen().get_height()
        _x, y = menu.get_position()
        check(y + h <= screen_h - 44, "menu sits above the bottom bar (bottom %d, bar top %d)" % (y + h, screen_h - 44))

        # 2. Submenu opens beside the parent; clicking a submenu entry sends Event clicked.
        more = button_named(menu, "More")
        more.emit("enter-notify-event", Gdk.Event.new(Gdk.EventType.ENTER_NOTIFY))
        pump(300)
        menus = menu_windows()
        subs = [m for m in menus if "Sub A" in labels(m)]
        check(len(menus) == 2 and len(subs) == 1, "submenu opens with its entries")
        if subs:
            sx, _sy = subs[0].get_position()
            mx, _my = menu.get_position()
            check(sx >= mx + menu.get_size()[0] or sx + subs[0].get_size()[0] <= mx,
                  "submenu is placed beside the parent menu")
            button_named(subs[0], "Sub A").clicked()
            pump(300)
            check(("menu", "Event", (7, "clicked")) in log, "submenu click sends Event(7, clicked)")
            check(len(menu_windows()) == 0, "menu closes after activation")

        # 3. Escape closes the menu.
        right_click(item)
        pump(1400)
        menus = menu_windows()
        check(len(menus) == 1, "menu reopens")
        if menus:
            e = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            e.keyval = Gdk.KEY_Escape
            menus[0].emit("key-press-event", e)
            pump(200)
            check(len(menu_windows()) == 0, "Escape closes the menu")

        # 4. Clicking an entry sends Event clicked and closes.
        right_click(item)
        pump(1400)
        menus = menu_windows()
        if menus:
            button_named(menus[0], "Open").clicked()
            pump(300)
        check(("menu", "Event", (1, "clicked")) in log, "click sends Event(1, clicked)")
        check(len(menu_windows()) == 0, "menu closes after clicking an entry")

        # 5. An empty layout falls back to StatusNotifierItem.ContextMenu.
        state["layout"] = (0, {}, [])
        log.clear()
        right_click(item)
        pump(1400)
        check(("item", "ContextMenu") in log, "empty layout falls back to ContextMenu")
        check(len(menu_windows()) == 0, "empty layout shows no menu window")
        state["layout"] = FULL

        # 5b. With a tray menu open, clicking the bar's Power or Settings Hub button
        # closes the tray menu and launches the target panel instead of eating the click.
        spawned = []
        orig_spawn = bar._spawn_detached
        bar._spawn_detached = lambda cmd: spawned.append(list(cmd))
        try:
            def find_bar_btn(css_class):
                def walk(w):
                    if isinstance(w, Gtk.Button) and w.get_style_context().has_class(css_class):
                        return w
                    if isinstance(w, Gtk.Container):
                        for ch in w.get_children():
                            hit = walk(ch)
                            if hit is not None:
                                return hit
                    return None
                for top in Gtk.Window.list_toplevels():
                    hit = walk(top)
                    if hit is not None:
                        return hit
                return None

            for btn_name, css_cls, expected_script in (
                ("power", "demiarch-power-btn", "power.sh"),
                ("settings", "demiarch-settings-btn", "settings.sh"),
            ):
                right_click(tray_items()[0])
                pump(1200)
                check(len(menu_windows()) == 1, f"tray menu opens before bar {btn_name} click")
                btn = find_bar_btn(css_cls)
                check(btn is not None, f"bar has {btn_name} button")
                spawned.clear()
                if btn is not None:
                    btn.clicked()
                    pump(150)
                check(len(menu_windows()) == 0, f"bar {btn_name} click closes open tray menu")
                check(
                    any(any(expected_script in str(a) for a in cmd) for cmd in spawned),
                    f"bar {btn_name} click launches {expected_script} (got {spawned!r})",
                )
        finally:
            bar._spawn_detached = orig_spawn

        # 6. An item without a dbusmenu (Menu "/") gets ContextMenu directly.
        state["menu"] = "/"
        conn.emit_signal(None, "/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewIcon", None)
        pump(800)
        log.clear()
        items = tray_items()
        right_click(items[0])
        pump(500)
        check(("item", "ContextMenu") in log, "item without a Menu path falls back to ContextMenu")
        check(not any(entry[0] == "menu" for entry in log), "no dbusmenu calls without a Menu path")
        check(len(menu_windows()) == 0, "no menu window without a Menu path")
    except Exception:
        import traceback
        traceback.print_exc()
        failures.append("exception")
    finally:
        print("FAILURES %d" % len(failures), flush=True)
        os._exit(1 if failures else 0)

Gtk.main = checks
sys.argv = [os.environ["BAR_PY"], "run"]
bar.run_bar_daemon()
'''


class TestTrayMenuGtk(unittest.TestCase):
    def test_tray_context_menu_under_xvfb(self):
        xvfb = shutil.which("xvfb-run")
        if not xvfb or not shutil.which("dbus-run-session"):
            self.skipTest("xvfb-run or dbus-run-session not installed")
        with tempfile.TemporaryDirectory(prefix="tray-menu-397-") as tmp:
            probe = os.path.join(tmp, "probe.py")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write(GTK_PROBE)
            runtime = os.path.join(tmp, "run")
            os.makedirs(runtime, mode=0o700)
            env = dict(os.environ, BAR_PY=BAR_PY, HOME=os.path.join(tmp, "home"),
                       XDG_RUNTIME_DIR=runtime, XDG_CONFIG_HOME=os.path.join(tmp, "config"),
                       PYTHONUNBUFFERED="1")
            env.pop("WAYLAND_DISPLAY", None)
            proc = subprocess.run(
                ["dbus-run-session", "--", xvfb, "-a", "-s", "-screen 0 1920x1080x24",
                 sys.executable, probe],
                env=env, capture_output=True, text=True, timeout=120,
            )
        lines = [ln for ln in proc.stdout.splitlines() if ln.startswith(("ok ", "FAIL ", "FAILURES"))]
        print("\n".join(lines))
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-4000:])
        self.assertIn("FAILURES 0", proc.stdout)
        self.assertGreaterEqual(sum(1 for ln in lines if ln.startswith("ok ")), 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
