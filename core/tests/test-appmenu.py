#!/usr/bin/env python3
"""Checks the global app menu (#16): appmenu.py's label/shortcut/registrar/menu parsing and
Waybar slot JSON, plus appmenu-slot.sh's output when the daemon runs, is gone, or never ran.

No Hyprland or D-Bus needed:  core/tests/test-appmenu.py"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

here = os.path.dirname(os.path.abspath(__file__))
waybar = os.path.join(here, "..", "desktops", "shared", "waybar")
script = os.path.join(waybar, "appmenu.py")
slot_sh = os.path.join(waybar, "appmenu-slot.sh")

spec = importlib.util.spec_from_loader("appmenu", loader=None)
appmenu = importlib.util.module_from_spec(spec)
appmenu.__file__ = script
with open(script, encoding="utf-8") as handle:
    exec(compile(handle.read(), script, "exec"), appmenu.__dict__)  # noqa: S102


def top(label, children=None, kind="item"):
    return {"id": 0, "type": kind, "label": label, "children": children or []}


class Labels(unittest.TestCase):
    def test_mnemonics(self):
        self.assertEqual(appmenu.clean_label("_File"), "File")
        self.assertEqual(appmenu.clean_label("&Edit"), "Edit")
        self.assertEqual(appmenu.clean_label("Save _As…"), "Save As…")
        self.assertEqual(appmenu.clean_label("Fish && Chips"), "Fish & Chips")
        self.assertEqual(appmenu.clean_label("a__b"), "a_b")
        self.assertEqual(appmenu.clean_label("snake_ case & more"), "snake_ case & more")
        self.assertEqual(appmenu.clean_label(""), "")
        self.assertEqual(appmenu.clean_label(None), "")

    def test_shortcuts(self):
        self.assertEqual(appmenu.format_shortcut([["Control", "s"]]), "Ctrl+S")
        self.assertEqual(appmenu.format_shortcut([["Control", "Shift", "z"]]), "Ctrl+Shift+Z")
        self.assertEqual(appmenu.format_shortcut([]), "")
        self.assertEqual(appmenu.format_shortcut(None), "")

    def test_title_truncation(self):
        self.assertEqual(appmenu.truncate_title("Ghostty"), "Ghostty")
        long = "x" * 80
        out = appmenu.truncate_title(long)
        self.assertEqual(len(out), 60)
        self.assertTrue(out.endswith("…"))


class Registrar(unittest.TestCase):
    def test_register_get_unregister(self):
        store = appmenu.RegistrarStore()
        self.assertEqual(store.get_for_window(7), ("", "/"))
        store.register(7, ":1.42", "/MenuBar/1", pid=100)
        self.assertEqual(store.get_for_window(7), (":1.42", "/MenuBar/1"))
        self.assertEqual(store.get_all(), [(7, ":1.42", "/MenuBar/1")])
        self.assertTrue(store.unregister(7))
        self.assertFalse(store.unregister(7))
        self.assertEqual(store.get_all(), [])

    def test_match_by_pid(self):
        store = appmenu.RegistrarStore()
        store.register(1, ":1.10", "/a", pid=100)
        store.register(2, ":1.20", "/b", pid=200)
        self.assertEqual(store.match_active_window({"pid": 200, "class": "x"})["path"], "/b")
        self.assertEqual(store.match_active_window({"pid": 100})["service"], ":1.10")
        self.assertIsNone(store.match_active_window({"pid": 300}))
        self.assertIsNone(store.match_active_window({}))
        self.assertIsNone(appmenu.RegistrarStore().match_active_window({"pid": 100}))

    def test_match_uses_service_pids_and_latest_registration(self):
        store = appmenu.RegistrarStore()
        store.register(1, ":1.10", "/old")
        store.register(2, ":1.10", "/new")
        self.assertEqual(store.match_active_window({"pid": 55}, {":1.10": 55})["path"], "/new")

    def test_service_exit_drops_its_windows(self):
        store = appmenu.RegistrarStore()
        store.register(1, ":1.10", "/a", pid=1)
        store.register(2, ":1.10", "/b", pid=1)
        store.register(3, ":1.11", "/c", pid=2)
        self.assertEqual(sorted(store.unregister_service(":1.10")), [1, 2])
        self.assertEqual(store.get_all(), [(3, ":1.11", "/c")])


class DbusmenuParsing(unittest.TestCase):
    def test_layout(self):
        layout = (0, {}, [
            (1, {"label": "_File", "children-display": "submenu"}, [
                (10, {"label": "_New"}, []),
                (11, {"type": "separator"}, []),
                (12, {"type": "separator"}, []),
                (13, {"label": "_Save", "shortcut": [["Control", "s"]]}, []),
                (14, {"label": "Hidden", "visible": False}, []),
                (15, {"label": "Wrap", "toggle-type": "checkmark", "toggle-state": 1,
                      "enabled": False}, []),
                (16, {"type": "separator"}, []),
            ]),
            (2, {"label": "&Edit"}, []),
        ])
        root = appmenu.parse_dbusmenu_layout(layout)
        self.assertEqual([c["label"] for c in root["children"]], ["File", "Edit"])
        kids = root["children"][0]["children"]
        self.assertEqual([k["label"] or k["type"] for k in kids], ["New", "separator", "Save", "Wrap"])
        self.assertEqual(kids[2]["shortcut"], "Ctrl+S")
        self.assertFalse(kids[3]["enabled"])
        self.assertEqual(kids[3]["toggle_type"], "checkmark")
        self.assertEqual(kids[3]["toggle_state"], 1)
        self.assertTrue(root["children"][0]["has_submenu"])

    def test_bad_input(self):
        self.assertIsNone(appmenu.parse_dbusmenu_layout(None))
        self.assertIsNone(appmenu.parse_dbusmenu_layout((1, {})))


class GtkParsing(unittest.TestCase):
    def test_menubar_sections_and_submenus(self):
        groups = [
            (0, 0, [
                {"label": "_File", ":submenu": (0, 1)},
                {"label": "_View", ":submenu": (0, 2)},
            ]),
            (0, 1, [
                {"label": "_New", "action": "app.new"},
                {":section": (0, 3)},
            ]),
            (0, 3, [
                {"label": "_Quit", "action": "app.quit"},
            ]),
            (0, 2, [
                {"label": "Dark", "action": "app.theme", "target": "dark"},
                {"label": "Wrap", "action": "app.wrap"},
                {"label": "Locked", "action": "app.locked"},
            ]),
        ]
        states = {
            "theme": {"enabled": True, "state": "dark"},
            "wrap": {"enabled": True, "state": False},
            "locked": {"enabled": False, "state": None},
        }
        items = appmenu.parse_gtk_menus(groups, action_states=states)
        self.assertEqual([i["label"] for i in items], ["File", "View"])
        file_items = items[0]["children"]
        self.assertEqual([f["label"] or f["type"] for f in file_items], ["New", "separator", "Quit"])
        view = {v["label"]: v for v in items[1]["children"]}
        self.assertEqual((view["Dark"]["toggle_type"], view["Dark"]["toggle_state"]), ("radio", 1))
        self.assertEqual((view["Wrap"]["toggle_type"], view["Wrap"]["toggle_state"]), ("checkmark", 0))
        self.assertFalse(view["Locked"]["enabled"])

    def test_candidate_paths(self):
        paths = appmenu.gtk_candidate_paths("org.gnome.gedit", "org.gnome.gedit")
        self.assertIn("/org/gnome/gedit/menus/menubar", paths)
        self.assertEqual(appmenu.gtk_candidate_paths(":1.5", "ghostty"), [])


class WaybarOutput(unittest.TestCase):
    def test_menu_present_keeps_title(self):
        items = [top("_File", [top("New")]), top("&Edit"), top("", kind="separator"), top("View")]
        slots, title, state = appmenu.build_slot_outputs(items, "doc.txt - Editor", "Editor")
        self.assertEqual(len(slots), 8)
        self.assertEqual([s["text"] for s in slots[:3]], ["File", "Edit", "View"])
        self.assertTrue(all(s["text"] == "" for s in slots[3:]))
        self.assertEqual(slots[0]["tooltip"], "Editor — File")
        # The title stays right after dA; the menu labels follow it.
        self.assertEqual(title, {"text": "doc.txt - Editor", "tooltip": "doc.txt - Editor",
                                 "class": "active"})
        self.assertEqual(len(state), 3)

    def test_no_menu_falls_back_to_title(self):
        for items in ([], None, [top("", kind="separator")]):
            slots, title, state = appmenu.build_slot_outputs(items, "Terminal  ~", "ghostty")
            self.assertTrue(all(s == {"text": "", "class": "empty"} for s in slots))
            self.assertEqual(title, {"text": "Terminal ~", "tooltip": "Terminal ~", "class": "active"})
            self.assertEqual(state, [])

    def test_no_menu_no_window(self):
        slots, title, _ = appmenu.build_slot_outputs([], "", "")
        self.assertEqual(title, {"text": "", "class": "empty"})
        self.assertTrue(all(s["text"] == "" for s in slots))

    def test_overflow(self):
        items = [top(f"M{i}") for i in range(10)]
        slots, title, state = appmenu.build_slot_outputs(items, "t", "app")
        self.assertEqual([s["text"] for s in slots], [f"M{i}" for i in range(7)] + ["»"])
        self.assertTrue(state[-1]["overflow"])
        self.assertEqual([i["label"] for i in state[-1]["items"]], ["M7", "M8", "M9"])
        self.assertEqual(title["text"], "t")

    def test_menu_present_without_window_title(self):
        _, title, _ = appmenu.build_slot_outputs([top("File")], "", "app")
        self.assertEqual(title, {"text": "", "class": "empty"})

    def test_long_title_truncated_with_menu(self):
        long = "x" * 90
        _, title, _ = appmenu.build_slot_outputs([top("File")], long, "app")
        self.assertEqual(title["text"], appmenu.truncate_title(long))
        self.assertEqual(title["tooltip"], long)

    def test_exactly_eight(self):
        slots, _, state = appmenu.build_slot_outputs([top(f"M{i}") for i in range(8)])
        self.assertEqual(slots[7]["text"], "M7")
        self.assertFalse(any(s["overflow"] for s in state))

    def test_state_files_round_trip(self):
        tmp = tempfile.mkdtemp()
        try:
            slots, title, state = appmenu.build_slot_outputs([top("File")], "x", "y")
            appmenu.write_waybar_state(os.path.join(tmp, "demiarch-appmenu"), slots, title,
                                       {"slots": state})
            with open(os.path.join(tmp, "demiarch-appmenu", "slot-0.json"), encoding="utf-8") as h:
                self.assertEqual(json.load(h)["text"], "File")
            env = dict(os.environ, XDG_RUNTIME_DIR=tmp)
            out = subprocess.run([sys.executable, script, "slot", "title"], env=env,
                                 capture_output=True, text=True, check=True).stdout
            self.assertEqual(json.loads(out)["text"], "x")
        finally:
            shutil.rmtree(tmp)


class SlotScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.state = os.path.join(self.tmp, "demiarch-appmenu")
        os.makedirs(self.state)
        self._stub("hyprctl", '#!/bin/sh\necho \'{"title":"Ghostty — ~/x","class":"ghostty","pid":5}\'\n')
        self.daemon = None

    def tearDown(self):
        if self.daemon:
            self.daemon.kill()
            self.daemon.wait()
        shutil.rmtree(self.tmp)

    def _stub(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w", encoding="utf-8") as h:
            h.write(body)
        os.chmod(path, 0o755)

    def run_slot(self, *args, hypr=True):
        env = dict(os.environ, XDG_RUNTIME_DIR=self.tmp, PATH=self.bin + ":" + os.environ["PATH"])
        if hypr:
            env["HYPRLAND_INSTANCE_SIGNATURE"] = "test"
        else:
            env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        out = subprocess.run([slot_sh, *args], env=env, capture_output=True, text=True, check=True)
        self.assertEqual(out.stderr, "")
        return json.loads(out.stdout)

    def start_daemon(self):
        self.daemon = subprocess.Popen(["sleep", "60"])
        with open(os.path.join(self.state, "daemon.pid"), "w", encoding="utf-8") as h:
            h.write(f"{self.daemon.pid}\n")

    def test_no_daemon_title_falls_back_to_hyprctl(self):
        self.assertEqual(self.run_slot("title")["text"], "Ghostty — ~/x")
        self.assertEqual(self.run_slot("0"), {"text": "", "class": "empty"})

    def test_no_daemon_outside_hyprland(self):
        self.assertEqual(self.run_slot("title", hypr=False), {"text": "", "class": "empty"})

    def test_dead_daemon_is_ignored(self):
        self.start_daemon()
        self.daemon.kill()
        self.daemon.wait()
        with open(os.path.join(self.state, "slot-0.json"), "w", encoding="utf-8") as h:
            h.write('{"text":"Stale"}\n')
        self.assertEqual(self.run_slot("0"), {"text": "", "class": "empty"})
        self.assertEqual(self.run_slot("title")["text"], "Ghostty — ~/x")

    def test_running_daemon_menu_and_fallback(self):
        self.start_daemon()
        slots, title, state = appmenu.build_slot_outputs([top("File"), top("Edit")], "Doc", "ed")
        appmenu.write_waybar_state(self.state, slots, title, {"slots": state})
        self.assertEqual(self.run_slot("0")["text"], "File")
        self.assertEqual(self.run_slot("1")["text"], "Edit")
        self.assertEqual(self.run_slot("2")["text"], "")
        self.assertEqual(self.run_slot("title")["text"], "Doc")
        slots, title, state = appmenu.build_slot_outputs([], "Doc", "ed")
        appmenu.write_waybar_state(self.state, slots, title, {"slots": state})
        self.assertEqual(self.run_slot("0")["text"], "")
        self.assertEqual(self.run_slot("title")["text"], "Doc")

    def test_unknown_slot(self):
        self.assertEqual(self.run_slot("9"), {"text": "", "class": "empty"})


class BarOrder(unittest.TestCase):
    def test_title_comes_before_menu_slots(self):
        import re
        path = os.path.join(waybar, "config.jsonc")
        with open(path, encoding="utf-8") as h:
            text = re.sub(r"(?m)^\s*//.*$", "", h.read())
        left = json.loads(text)[0]["modules-left"]
        self.assertEqual(left[0], "custom/settings")
        self.assertEqual(left[1], "custom/window-title")
        self.assertLess(left.index("custom/window-title"), left.index("custom/menu-0"))
        self.assertEqual(left[2:], [f"custom/menu-{i}" for i in range(8)])


class PopupPlacement(unittest.TestCase):
    def test_title_shifts_popup_right(self):
        slots = [{"overflow": False, "item": top("File")}]
        without = appmenu.popup_left_margin(0, "", slots)
        with_title = appmenu.popup_left_margin(0, "Document", slots)
        self.assertGreater(with_title, without)
        self.assertEqual(with_title - without, round(6 + 20 + len("Document") * 8.4))

    def test_later_slots_are_further_right(self):
        slots = [{"overflow": False, "item": top("_File")},
                 {"overflow": False, "item": top("Edit")}]
        a = appmenu.popup_left_margin(0, "Doc", slots)
        b = appmenu.popup_left_margin(1, "Doc", slots)
        c = appmenu.popup_left_margin(2, "Doc", slots)
        self.assertLess(a, b)
        self.assertLess(b, c)
        self.assertEqual(b - a, round(6 + 16 + 4 * 8.4))


class PopupLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
        shutil.rmtree(self.tmp)

    def fake_popup(self, slot):
        # A live process whose command line looks like `appmenu.py popup N`.
        # (A copy of this interpreter named appmenu.py, run with "popup" as an argument.)
        link = os.path.join(self.tmp, "appmenu.py")
        if not os.path.exists(link):
            shutil.copy(sys.executable, link)
        p = subprocess.Popen([link, "-c", "import time; time.sleep(60)", "popup", str(slot)])
        self.procs.append(p)
        time.sleep(0.1)
        with open(os.path.join(self.tmp, "popup.pid"), "w", encoding="utf-8") as h:
            h.write(f"{p.pid} {slot}\n")
        return p

    def test_action(self):
        self.assertEqual(appmenu.popup_action(None, 2), "open")
        self.assertEqual(appmenu.popup_action(2, 2), "toggle")
        self.assertEqual(appmenu.popup_action(1, 2), "replace")

    def test_nothing_open_records_this_process(self):
        self.assertEqual(appmenu.claim_popup(self.tmp, 0), "open")
        self.assertEqual(appmenu.read_popup_record(os.path.join(self.tmp, "popup.pid")),
                         (os.getpid(), 0))
        appmenu.release_popup(self.tmp)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "popup.pid")))

    def test_stale_record_is_ignored(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        with open(os.path.join(self.tmp, "popup.pid"), "w", encoding="utf-8") as h:
            h.write(f"{dead.pid} 0\n")
        self.assertEqual(appmenu.claim_popup(self.tmp, 0), "open")

    def test_same_slot_toggles_closed(self):
        p = self.fake_popup(3)
        self.assertTrue(appmenu._popup_is_alive(p.pid))
        self.assertEqual(appmenu.claim_popup(self.tmp, 3), "toggle")
        p.wait(timeout=3)
        self.assertIsNone(appmenu.read_popup_record(os.path.join(self.tmp, "popup.pid")))

    def test_other_slot_replaces(self):
        p = self.fake_popup(1)
        self.assertEqual(appmenu.claim_popup(self.tmp, 4), "replace")
        p.wait(timeout=3)
        self.assertEqual(appmenu.read_popup_record(os.path.join(self.tmp, "popup.pid")),
                         (os.getpid(), 4))

    def test_unrelated_pid_is_not_a_popup(self):
        p = subprocess.Popen(["sleep", "30"])
        self.procs.append(p)
        self.assertFalse(appmenu._popup_is_alive(p.pid))


class Reconnect(unittest.TestCase):
    def test_backoff_doubles_and_caps(self):
        d = appmenu.RECONNECT_MIN_MS
        seen = [d]
        for _ in range(6):
            d = appmenu.next_backoff_ms(d)
            seen.append(d)
        self.assertEqual(seen[:3], [500, 1000, 2000])
        self.assertEqual(seen[-1], appmenu.RECONNECT_MAX_MS)
        self.assertEqual(appmenu.next_backoff_ms(10), appmenu.RECONNECT_MIN_MS)

    def test_socket_path(self):
        self.assertEqual(appmenu.hyprland_socket_path("/run/user/1000", "abc"),
                         "/run/user/1000/hypr/abc/.socket2.sock")

    def test_daemon_reconnects_after_socket_drop(self):
        try:
            import gi  # noqa: F401
            from gi.repository import GLib
        except (ImportError, ValueError):
            self.skipTest("PyGObject not available")
        import socket as socketlib
        tmp = tempfile.mkdtemp()
        old = dict(os.environ)
        servers = []
        try:
            os.environ["XDG_RUNTIME_DIR"] = tmp
            os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "sig"
            sock_dir = os.path.join(tmp, "hypr", "sig")
            os.makedirs(sock_dir)
            path = os.path.join(sock_dir, ".socket2.sock")

            def listen():
                srv = socketlib.socket(socketlib.AF_UNIX, socketlib.SOCK_STREAM)
                srv.bind(path)
                srv.listen(2)
                servers.append(srv)
                return srv

            srv = listen()
            daemon = appmenu.AppMenuDaemon.__new__(appmenu.AppMenuDaemon)
            daemon.GLib = GLib
            daemon._sock = None
            daemon._sock_watch = None
            daemon._sock_buf = b""
            daemon._reconnect_pending = False
            daemon._reconnect_delay_ms = appmenu.RECONNECT_MIN_MS
            refreshes = []
            daemon._schedule_refresh = lambda: refreshes.append(1)
            loop = GLib.MainLoop()
            daemon._connect_hyprland_socket()
            self.assertIsNotNone(daemon._sock)
            conn, _ = srv.accept()
            # Hyprland goes away: close the server and the client end.
            conn.close()
            srv.close()
            os.unlink(path)

            state = {"reconnected": False}

            def relisten():
                listen()
                return False

            def check():
                if daemon._sock is not None and refreshes:
                    state["reconnected"] = True
                    loop.quit()
                return True

            def give_up():
                loop.quit()
                return False

            GLib.timeout_add(700, relisten)
            GLib.timeout_add(100, check)
            GLib.timeout_add(8000, give_up)
            loop.run()
            self.assertTrue(state["reconnected"])
        finally:
            os.environ.clear()
            os.environ.update(old)
            for s in servers:
                s.close()
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main(verbosity=1)
