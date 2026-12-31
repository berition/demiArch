#!/usr/bin/env python3
"""Local assistant as a shared bottom-center tray panel (#610)."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import re
import sys
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("assistant_panel_base", str(HERE / "test-local-assistant-610.py"))
spec = importlib.util.spec_from_loader(loader.name, loader)
base = importlib.util.module_from_spec(spec)
loader.exec_module(base)
assistant = base.assistant


class AssistantPanelTests(base.WindowTests):
    def setUp(self):
        super().setUp()
        self.enable()
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def chat_window(self):
        self.c = self.open(self.absent())
        return self.c

    def dismiss(self, kind):
        from gi.repository import Gdk
        win = self.c.win
        win._placement_guard_until = 0
        if kind == "leave":
            event = Gdk.Event.new(Gdk.EventType.ENTER_NOTIFY)
            event.detail = Gdk.NotifyType.NONLINEAR
            win._on_pointer_enter(win, event)
            win._on_pointer_leave(win, event)
            if win._leave_close_source is not None:
                self.wait(0.55)
        elif kind == "outside":
            if win.hold_open:
                win._outside_click()
            else:
                self.assertIsNotNone(win._backdrop)
                win._backdrop.on_click()
        elif kind == "focus":
            with mock.patch.object(win, "has_toplevel_focus", return_value=False):
                win._close_if_still_unfocused()
        self.wait(0.05)

    def wait(self, seconds):
        end = time.monotonic() + seconds
        context = self.GLib.MainContext.default()
        while time.monotonic() < end:
            while context.pending():
                context.iteration(False)
            time.sleep(0.01)

    def card(self):
        p = assistant.toolset.Proposal("set_mode", {"mode": "tiling"}, "Switch to tiling?", [])
        self.c.tools.proposals[p.token] = p
        self.c.add_proposal(self.c.messages, p)
        return p

    def test_shared_bottom_center_panel_and_class(self):
        c = self.chat_window()
        win = c.win
        self.assertIsInstance(win, self.dg.CornerPanelWindow)
        self.assertEqual(win.anchor, "south")
        self.assertEqual(win.window_class, "org.demiarch.panel.south")
        self.assertEqual(self.GLib.get_prgname(), "org.demiarch.panel.south")
        self.assertIsNotNone(win.header)
        self.assertTrue(win.close_on_leave)
        self.assertEqual(win._placer.anchor, "south")
        monitor = {
            "id": 0, "name": "DP-1", "x": 0, "y": 0,
            "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }
        x, y = self.dg.compute_popup_position(win.anchor, 560, 600, monitor)
        self.assertEqual(x, (1920 - 560) // 2)
        self.assertGreater(y, 1080 // 4)
        self.assertLessEqual(y + 600, 1080 - 44)
        rules = (base.HYPR / "rules.lua").read_text()
        block = rules[rules.index('name = "bar-corner-panel"'):]
        block = block[:block.index("})")]
        pattern = re.search(r'class\s*=\s*"([^"]+)"', block).group(1)
        self.assertRegex(win.window_class, pattern)
        self.assertNotIn("no_blur = true", block)

    def test_open_focuses_panel_and_moves_cursor_to_its_center(self):
        c = self.chat_window()
        c.win.hide()
        calls = []
        client = {"address": "0xabc", "pid": os.getpid(), "class": "org.demiarch.panel.south",
                  "at": [680, 430], "size": [560, 600], "mapped": True}
        other = dict(client, address="0xdef", pid=os.getpid() + 100000)

        def dispatch(expr, **kwargs):
            calls.append(expr)
            return True

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(self.dg, "hyprctl_json", side_effect=lambda args, **kw:
                               [other, client] if args == ["clients"] else None), \
             mock.patch.object(self.dg, "hyprctl_dispatch", side_effect=dispatch), \
             mock.patch.object(c.win, "present", wraps=c.win.present) as present:
            c.win.show()
            self.pump(lambda: len(calls) >= 2)
            # On Hyprland, present() can block waiting for an xdg-activation token.
            self.assertFalse(present.called)
        self.assertEqual(calls, [
            'hl.dsp.focus({ window = "address:0xabc" })',
            "hl.dsp.cursor.move({ x = 960, y = 730 })",
        ])
        self.assertIs(c.win.get_focus(), c.entry)
        self.assertTrue(c.win._pointer_inside)

    def test_cursor_leave_closes_panel(self):
        self.chat_window()
        self.dismiss("leave")
        self.pump(lambda: self.c.closed)

    def test_outside_click_closes_panel(self):
        self.chat_window()
        self.dismiss("outside")
        self.pump(lambda: self.c.closed)

    def test_pending_confirm_card_keeps_panel_open(self):
        c = self.chat_window()
        p = self.card()
        for kind in ("leave", "outside", "focus"):
            self.dismiss(kind)
            self.assertFalse(c.closed, kind)
        c.cancel_proposal(p)
        self.assertFalse(c.win.hold_open)
        self.assertFalse(c.closed)
        self.dismiss("leave")
        self.pump(lambda: c.closed)

    def test_streaming_reply_keeps_panel_open(self):
        c = self.chat_window()
        c.model = "qwen3.5:4b"
        c.port = 1
        c.cache = (assistant.current_mode(), [])
        started = threading.Event()

        def converse(port, model, messages, op, on_text, tools, on_read=None):
            on_text("Working on it.")
            started.set()
            self.release.wait(5)
            return []

        with mock.patch.object(assistant, "converse", side_effect=converse):
            self.send("Hello")
            self.pump(started.is_set)
            self.pump(lambda: "Working on it." in self.texts())
            for kind in ("leave", "outside", "focus"):
                self.dismiss(kind)
                self.assertFalse(c.closed, kind)
            self.release.set()
            self.pump(lambda: c.op is None)
        self.assertFalse(c.win.hold_open)
        self.assertFalse(c.closed)
        self.dismiss("outside")
        self.pump(lambda: c.closed)

    def test_close_clears_chat(self):
        c = self.chat_window()
        self.send("keyboard shortcuts")
        self.pump(lambda: c.op is None)
        p = self.card()
        c.entry.set_text("unsent question")
        self.assertTrue(c.history)
        self.assertTrue(c.messages.get_children())
        c.win.close()
        self.pump(lambda: c.closed)
        self.assertEqual(c.history, [])
        self.assertEqual(c.cards, [])
        self.assertEqual(c.messages.get_children(), [])
        self.assertEqual(c.entry.get_text(), "")
        self.assertNotIn(p.token, c.tools.proposals)


    def test_direct_close_hides_panel_and_backdrop(self):
        c = self.chat_window()
        backdrop = c.win._backdrop
        self.assertIsNotNone(backdrop)
        c.close()
        self.assertFalse(c.win.get_visible())
        self.assertFalse(any(window.get_visible() for window in backdrop.windows))

    def test_bottom_center_panel_maps_visible_without_python_mcp(self):
        with mock.patch.object(assistant.assistant_mcp, "helper_missing", return_value=True):
            c = assistant.ChatWindow(
                self.dg, assistant.Connection(self.absent(), self.absent(), mock.Mock(return_value=False)))
            self.addCleanup(c.close)
            c.show_missing_helper_notice()
            c.win.show_all()
            c.connect()
            loop_ticked = []
            self.GLib.idle_add(lambda: (loop_ticked.append(True), False)[1])
            deadline = time.monotonic() + 5.0
            context = self.GLib.MainContext.default()
            while time.monotonic() < deadline:
                while context.pending():
                    context.iteration(False)
                if c.win.get_mapped() and c.win.get_visible() and loop_ticked:
                    break
                time.sleep(0.01)
            self.assertTrue(c.win.get_mapped(), "bottom-center assistant panel did not map within 5s")
            self.assertTrue(c.win.get_visible(), "bottom-center assistant panel is not visible")
            self.assertTrue(loop_ticked, "GTK main loop was blocked")
            labels = []

            def collect_labels(widget):
                if isinstance(widget, self.Gtk.Label):
                    labels.append(widget.get_text())
                if isinstance(widget, self.Gtk.Container):
                    for child in widget.get_children():
                        collect_labels(child)

            collect_labels(c.messages)
            self.assertIn(assistant.assistant_mcp.MISSING_PACKAGE, labels)

    def test_main_starts_with_panel_class_and_reveals_when_client_class_differs(self):
        # X11 copies WM_CLASS when the Gtk.Window is constructed, before
        # CornerPanelWindow switches the class, so main() must set the panel class first.
        source = (base.HYPR / "assistant.py").read_text()
        main_src = source[source.index("\ndef main():"):]
        self.assertIn('dg.init(dg.panel_window_class("bottom-center"))', main_src)
        self.assertNotIn('dg.init("org.demiarch.float")', main_src)

        # Hyprland reports the assistant under a different class than the placer expects.
        # The panel must still be revealed by the safety timeout, with the loop running.
        pid = os.getpid()
        queries = []

        def query(args, **_kwargs):
            queries.append(list(args))
            if args == ["clients"]:
                return [{"address": "0x1234", "class": "org.demiarch.float",
                         "initialClass": "org.demiarch.float", "title": "Local AI assistant",
                         "at": [900, 400], "size": [566, 291], "pid": pid,
                         "mapped": True, "hidden": False}]
            if args == ["monitors"]:
                return [{"id": 0, "name": "DP-4", "x": 0, "y": 0, "width": 3840, "height": 2160,
                         "scale": 1.5, "transform": 0, "reserved": [0, 44, 0, 44],
                         "focused": True, "disabled": False}]
            if args == ["cursorpos"]:
                return {"x": 1280, "y": 720}
            return None

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(self.dg, "hyprctl_json", side_effect=query), \
             mock.patch.object(self.dg, "hyprctl_dispatch", return_value=True), \
             mock.patch.object(assistant.assistant_mcp, "helper_missing", return_value=True):
            c = assistant.ChatWindow(
                self.dg, assistant.Connection(self.absent(), self.absent(), mock.Mock(return_value=False)))
            self.addCleanup(c.close)
            c.show_missing_helper_notice()
            c.win.show_all()
            c.connect()
            self.assertTrue(c.win._placer._hidden_for_placement)
            ticks = []
            self.GLib.timeout_add(50, lambda: (ticks.append(time.monotonic()), True)[1])
            deadline = time.monotonic() + 5.0
            context = self.GLib.MainContext.default()
            while time.monotonic() < deadline:
                while context.pending():
                    context.iteration(False)
                if c.win.get_mapped() and not c.win._placer._hidden_for_placement \
                        and c.win.get_opacity() >= 0.99:
                    break
                time.sleep(0.01)
            self.assertTrue(c.win.get_mapped(), "assistant panel did not map within 5s")
            self.assertFalse(c.win._placer._hidden_for_placement,
                             "assistant panel stayed hidden for placement")
            self.assertGreaterEqual(c.win.get_opacity(), 0.99, "assistant panel stayed transparent")
            self.assertGreaterEqual(len(ticks), 5, "GTK main loop was blocked")
            self.assertIn(["clients"], queries)

    def test_show_all_keeps_panel_transparent_until_placer_reveals_it(self):
        pid = os.getpid()

        def query(args, **_kwargs):
            if args == ["clients"]:
                return [{"address": "0x1234", "class": "org.demiarch.panel.south",
                         "initialClass": "org.demiarch.panel.south", "title": "Local AI assistant",
                         "at": [900, 400], "size": [566, 291], "pid": pid,
                         "mapped": True, "hidden": False}]
            if args == ["monitors"]:
                return [{"id": 0, "name": "DP-4", "x": 0, "y": 0, "width": 3840, "height": 2160,
                         "scale": 1.5, "transform": 0, "reserved": [0, 44, 0, 44],
                         "focused": True, "disabled": False}]
            if args == ["cursorpos"]:
                return {"x": 1280, "y": 720}
            return None

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(self.dg, "hyprctl_json", side_effect=query), \
             mock.patch.object(self.dg, "hyprctl_dispatch", return_value=True):
            win = self.dg.CornerPanelWindow(
                "Local AI assistant", width=560, height=600,
                anchor="bottom-center", app_id="assistant", show_header=True)
            self.addCleanup(win.destroy)
            win.show_all()
            self.assertTrue(win._placer._hidden_for_placement)
            self.assertEqual(
                win.get_opacity(), 0.0,
                "show_all must leave the panel transparent until the placer reveals it",
            )

    def test_scrolled_windows_in_handles_cyclic_assistant_shaped_tree(self):
        class FakeContainer(self.Gtk.Box):
            def __init__(self):
                super().__init__()
                self._fake_children = []

            def get_children(self):
                return list(self._fake_children)

        root = FakeContainer()
        header = FakeContainer()
        content = FakeContainer()
        notice = FakeContainer()
        scroll = self.Gtk.ScrolledWindow()
        messages = FakeContainer()
        entry_row = FakeContainer()

        # Shape like the assistant panel, plus cycles back to ancestors and self.
        root._fake_children = [header, content]
        header._fake_children = [root]
        content._fake_children = [notice, scroll, entry_row]
        notice._fake_children = [notice, content]
        entry_row._fake_children = [root, messages]
        messages._fake_children = [content]

        found = self.dg._scrolled_windows_in(root, [])
        self.assertEqual(found, [scroll])


    def test_activation_has_no_nested_loop_or_blocking_wait(self):
        import ast
        import inspect
        for name in ("activate_panel", "_panel_mapped", "_activate_when_mapped", "_activate_panel_now"):
            source = inspect.getsource(getattr(assistant.ChatWindow, name))
            tree = ast.parse(source.lstrip())
            called = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    if isinstance(func, ast.Attribute):
                        called.add(func.attr)
                    elif isinstance(func, ast.Name):
                        called.add(func.id)
            for bad in ("main", "main_iteration", "main_iteration_do", "sleep", "iteration"):
                self.assertNotIn(bad, called, f"{name} calls {bad}")
        mapped = inspect.getsource(assistant.ChatWindow._panel_mapped)
        scheduled = inspect.getsource(assistant.ChatWindow.activate_panel)
        self.assertIn("idle_add", scheduled)

    def test_map_handler_does_not_present_and_present_is_deferred(self):
        c = self.chat_window()
        with mock.patch.object(c.win, "present", wraps=c.win.present) as present:
            c._panel_mapped()
            self.assertFalse(present.called, "present ran inside the map handler")
            self.assertIsNotNone(c._activation_idle)
            self.pump(lambda: c._activation_idle is None)
            self.assertTrue(present.called, "deferred present did not run")
        self.assertIs(c.win.get_focus(), c.entry)

    def test_scroll_guard_map_work_runs_once_when_map_repeats(self):
        from gi.repository import Gdk
        c = self.chat_window()
        win = c.win
        import inspect
        runs = []
        original = self.dg._scrolled_windows_in

        def counted(widget, found):
            frame = inspect.currentframe().f_back
            names = []
            while frame is not None:
                names.append(frame.f_code.co_name)
                frame = frame.f_back
            if widget is win and "_deferred_scroll_guards" in names:
                runs.append(1)
            return original(widget, found)

        def fire_map():
            event = Gdk.Event.new(Gdk.EventType.MAP)
            win.emit("map-event", event)

        with mock.patch.object(self.dg, "_scrolled_windows_in", side_effect=counted):
            # Let any earlier deferred work finish first.
            self.pump(lambda: not getattr(win, "_demiarch_scroll_map_pending", False))
            runs.clear()
            fire_map()
            fire_map()
            fire_map()
            self.assertEqual(runs, [], "scroll-guard walk ran inside the map handler")
            self.pump(lambda: not getattr(win, "_demiarch_scroll_map_pending", False))
            self.wait(0.05)
            self.assertEqual(len(runs), 1, f"expected one deferred walk, got {len(runs)}")

            # Re-entrant map while the deferred work runs must not queue another walk.
            def reentrant(widget, found):
                frame = inspect.currentframe().f_back
                names = []
                while frame is not None:
                    names.append(frame.f_code.co_name)
                    frame = frame.f_back
                if widget is win and "_deferred_scroll_guards" in names:
                    runs.append(1)
                    fire_map()
                return original(widget, found)

            with mock.patch.object(self.dg, "_scrolled_windows_in", side_effect=reentrant):
                runs.clear()
                fire_map()
                self.pump(lambda: not getattr(win, "_demiarch_scroll_map_pending", False))
                self.wait(0.05)
                self.assertEqual(len(runs), 1, f"re-entrant map queued extra work: {len(runs)}")

    def _debug_log_path(self):
        return Path(self.dg.secure_runtime_dir()) / "demiarch-popup.log"

    def test_panel_debug_logging_when_enabled(self):
        path = self._debug_log_path()
        if path.exists():
            path.unlink()
        with mock.patch.dict(os.environ, {"DEMIARCH_PANEL_DEBUG": "1"}):
            c = self.chat_window()
            c._panel_mapped()
            self.pump(lambda: c._activation_idle is None)
            self.wait(0.05)
        self.assertTrue(path.exists(), "debug log was not written")
        text = path.read_text()
        for step in ("realize", "map", "assistant-map-event", "assistant-present", "assistant-focus"):
            self.assertIn(f"[panel-debug] {step}", text, step)
        self.assertRegex(text, r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} pid=\d+ \[panel-debug\]")

    def test_panel_debug_logging_silent_when_unset(self):
        path = self._debug_log_path()
        if path.exists():
            path.unlink()
        env = dict(os.environ)
        env.pop("DEMIARCH_PANEL_DEBUG", None)
        with mock.patch.dict(os.environ, env, clear=True):
            c = self.chat_window()
            c._panel_mapped()
            self.pump(lambda: c._activation_idle is None)
            self.dg.panel_debug_log("map")
            c.win.hide()
        if path.exists():
            self.assertNotIn("[panel-debug]", path.read_text())


    def _rects_overlap(self, a, b):
        return not (a.x + a.width <= b.x or b.x + b.width <= a.x
                    or a.y + a.height <= b.y or b.y + b.height <= a.y)

    def _window_rect(self, widget):
        translated = widget.translate_coordinates(widget.get_toplevel(), 0, 0)
        if len(translated) == 3:
            ok, x, y = translated
            self.assertTrue(ok)
        else:
            x, y = translated
        alloc = widget.get_allocation()
        return type("R", (), {"x": x, "y": y, "width": alloc.width, "height": alloc.height})()

    def test_placed_panel_layout_keeps_header_conversation_and_apps_button(self):
        pid = os.getpid()

        holder = []

        def query(args, **_kwargs):
            if args == ["clients"]:
                size = list(holder[0].get_size()) if holder else [566, 533]
                return [{"address": "0x1234", "class": "org.demiarch.panel.south",
                         "initialClass": "org.demiarch.panel.south", "title": "Local AI assistant",
                         "at": [997, 1192], "size": size, "pid": pid,
                         "mapped": True, "hidden": False}]
            if args == ["monitors"]:
                return [{"id": 0, "name": "DP-4", "x": 0, "y": 0, "width": 3840, "height": 2160,
                         "scale": 1.5, "transform": 0, "reserved": [0, 44, 0, 44],
                         "focused": True, "disabled": False}]
            if args == ["cursorpos"]:
                return {"x": 1280, "y": 720}
            return None

        with mock.patch.object(assistant.assistant_mcp, "helper_missing", return_value=True), \
             mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(self.dg, "hyprctl_json", side_effect=query), \
             mock.patch.object(self.dg, "hyprctl_dispatch", return_value=True):
            c = assistant.ChatWindow(
                self.dg, assistant.Connection(self.absent(), self.absent(), mock.Mock(return_value=False)))
            self.addCleanup(c.win.destroy)
            self.addCleanup(c.close)
            holder.append(c.win)
            c.win.close_on_leave = False
            c.win._pointer_inside = True
            focus = mock.patch.object(c.win, "has_toplevel_focus", return_value=True)
            focus.start()
            self.addCleanup(focus.stop)
            c.show_missing_helper_notice()
            c.win.show_all()
            tick = self.GLib.timeout_add(50, lambda: True)
            self.addCleanup(lambda: self.GLib.source_remove(tick) if self.GLib.MainContext.default().find_source_by_id(tick) else None)
            self.pump(lambda: c.win.get_mapped() and not c.win._placer._hidden_for_placement)
            self.wait(0.1)
            win = c.win
            self.assertFalse(c.closed)
            self.assertTrue(win.get_mapped())
            self.assertFalse(win._placer._hidden_for_placement)
            width, height = win.get_size()
            self.assertEqual(tuple(win._placer._fitted_size), (566, win._fitted_height))
            self.assertGreaterEqual(height, 480, f"placed panel height {width}x{height} collapsed")
            self.assertEqual(height, win._placer._fitted_size[1])
            self.assertFalse(c.stop_button.get_visible())
            self.assertTrue(c.send_button.get_visible())
            self.assertGreaterEqual(c.scroll.get_allocation().height, 360,
                                    "conversation area collapsed")
            self.assertTrue(win.header.get_visible())
            self.assertTrue(win.header.get_mapped())
            self.assertGreater(win.header.get_allocation().height, 0, "header is not shown")
            self.assertIsNone(win.get_titlebar(), "assistant header should be inside the frame")
            button = None

            def find_button(widget):
                nonlocal button
                if isinstance(widget, self.Gtk.Button) and widget.get_label() == "Open Apps → Local AI assistant":
                    button = widget
                if isinstance(widget, self.Gtk.Container):
                    for child in widget.get_children():
                        find_button(child)

            find_button(win)
            self.assertIsNotNone(button)
            self.assertTrue(button.get_mapped())
            self.assertGreater(button.get_allocation().height, 10)
            self.assertFalse(
                self._rects_overlap(self._window_rect(button), self._window_rect(c.entry)),
                "Apps button overlaps the message input",
            )
            self.assertLessEqual(
                self._window_rect(button).y + button.get_allocation().height,
                self._window_rect(c.entry).y,
                "Apps button is not above the message input",
            )

    def test_install_notice_is_not_focusable_or_selected(self):
        with mock.patch.object(assistant.assistant_mcp, "helper_missing", return_value=True):
            c = assistant.ChatWindow(
                self.dg, assistant.Connection(self.absent(), self.absent(), mock.Mock(return_value=False)))
            self.addCleanup(c.close)
            self.addCleanup(c.win.destroy)
            c.show_missing_helper_notice()
            c.win.show_all()
            c.connect()
            self.pump(lambda: c.op is None)
            self.wait(0.2)
            notice = None

            def find_notice(widget):
                nonlocal notice
                if isinstance(widget, self.Gtk.Label) and "helper isn't installed" in widget.get_text():
                    notice = widget
                if isinstance(widget, self.Gtk.Container):
                    for child in widget.get_children():
                        find_notice(child)

            find_notice(c.win)
            self.assertIsNotNone(notice)
            self.assertFalse(notice.get_can_focus())
            self.assertFalse(notice.get_selection_bounds()[0])
            self.assertIs(c.win.get_focus(), c.entry)

    def test_stop_replaces_send_only_while_a_reply_is_generating(self):
        c = self.chat_window()
        self.assertTrue(c.send_button.get_visible())
        self.assertFalse(c.stop_button.get_visible())
        c.win.show_all()
        self.assertTrue(c.send_button.get_visible())
        self.assertFalse(c.stop_button.get_visible(), "show_all revealed Stop while idle")

        c.model = "qwen3.5:4b"
        c.port = 1
        c.cache = (assistant.current_mode(), [])
        started = threading.Event()

        def converse(port, model, messages, op, on_text, tools, on_read=None):
            on_text("Working on it.")
            started.set()
            self.release.wait(5)
            return []

        with mock.patch.object(assistant, "converse", side_effect=converse):
            self.send("Hello")
            self.pump(started.is_set)
            self.assertFalse(c.send_button.get_visible())
            self.assertTrue(c.stop_button.get_visible())
            c.win.show_all()
            self.assertFalse(c.send_button.get_visible())
            self.assertTrue(c.stop_button.get_visible())
            self.release.set()
            self.pump(lambda: c.op is None)
        self.assertTrue(c.send_button.get_visible())
        self.assertFalse(c.stop_button.get_visible())

        def failing(port, model, messages, op, on_text, tools, on_read=None):
            raise RuntimeError("model failed")

        with mock.patch.object(assistant, "converse", side_effect=failing):
            self.send("Again")
            self.pump(lambda: c.op is None)
        self.assertTrue(c.send_button.get_visible())
        self.assertFalse(c.stop_button.get_visible())


for _name in dir(base.WindowTests):
    if _name.startswith("test_") and _name not in AssistantPanelTests.__dict__:
        setattr(AssistantPanelTests, _name, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
