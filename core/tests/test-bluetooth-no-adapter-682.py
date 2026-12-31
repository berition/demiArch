#!/usr/bin/env python3
"""Regression tests for demiArch #682: show a missing Bluetooth adapter immediately."""
import contextlib
import importlib.util
import json
import os
import queue
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BT = os.path.join(ROOT, "core", "desktops", "shared", "hypr", "bluetooth.py")
spec = importlib.util.spec_from_file_location("bluetooth_no_adapter", BT)
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)

FAKE = r"""#!/usr/bin/env python3
import json, os, sys, time
base = os.environ["BT_TEST_BASE"]
args = sys.argv[1:]
with open(os.path.join(base, "calls"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args))
    fh.write(chr(10))
if os.path.exists(os.path.join(base, "hang")):
    time.sleep(120)
if args == ["show"]:
    print("Controller AA:BB:CC:DD:EE:FF (public)")
    print("	Name: Desk")
    print("	Powered: yes")
elif args == ["devices"]:
    print("Device 11:22:33:44:55:66 Headphones")
"""


class Widget:
    def __init__(self, *args, **kwargs):
        self.children = []
        self.label = kwargs.get("label", "")
        self.active = False

    def pack_start(self, child, *args):
        self.children.append(child)

    def pack_end(self, child, *args):
        self.children.append(child)

    def get_children(self):
        return list(self.children)

    def remove(self, child):
        self.children.remove(child)

    def show_all(self):
        pass

    def set_ellipsize(self, value): pass
    def set_line_wrap(self, value):
        pass

    def connect(self, *args):
        pass

    def set_active(self, value):
        self.active = value


class FakeWindow:
    def __init__(self, header, **kwargs):
        self.header = header
        self.statuses = []
        self.ready = False

    def add_header_button(self, *args, **kwargs):
        pass

    def connect(self, *args):
        pass

    def set_status(self, text, error=False):
        self.statuses.append((text, error))

    def mark_content_ready(self):
        self.ready = True


class NoAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name
        self.sysfs = os.path.join(self.base, "sysfs")
        os.mkdir(self.sysfs)
        self.fake = os.path.join(self.base, "bluetoothctl")
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(FAKE)
        os.chmod(self.fake, 0o755)
        env = mock.patch.dict(os.environ, {
            "BT_TEST_BASE": self.base,
            "BLUETOOTHCTL_BIN": self.fake,
            "DEMIARCH_BLUETOOTH_SYSFS": self.sysfs,
        })
        env.start()
        self.addCleanup(env.stop)

        self.idle = queue.Queue()
        self.timers = {}
        self.next_timer = 1

        def timeout_add(_ms, callback):
            timer = self.next_timer
            self.next_timer += 1
            self.timers[timer] = callback
            return timer

        self.glib = types.SimpleNamespace(
            idle_add=lambda callback, *args: self.idle.put((callback, args)),
            timeout_add=timeout_add,
            source_remove=lambda timer: self.timers.pop(timer),
        )
        self.header = Widget()
        self.header.pack_end = lambda *args: None
        self.subtitles = []
        self.header.set_subtitle = self.subtitles.append
        self.window = FakeWindow(self.header)
        self.body = Widget()
        self.power = Widget()
        dg = types.SimpleNamespace(
            SettingsWindow=lambda *args, **kwargs: self.window,
            header_switch=lambda *args: (Widget(), self.power),
            scrolled_card_list=lambda win: (Widget(), self.body),
            preserve_scroll=lambda *args: contextlib.nullcontext(),
            scrolled_ancestor=lambda *args: None,
            style=lambda *args: None,
            add_section_title=lambda *args, **kwargs: None,
        )
        gtk = types.SimpleNamespace(Orientation=types.SimpleNamespace(VERTICAL=1), Box=Widget, Label=Widget, Button=Widget,
                                    Spinner=mock.Mock(side_effect=AssertionError("spinner")))
        self.dg, self.gtk = dg, gtk
        self.app = None
        self.addCleanup(self.close)

    def close(self):
        if self.app is not None and not self.app.closed:
            self.app._on_destroy()

    def open(self):
        self.app = bt.BluetoothWindow(self.dg, self.gtk, self.glib)
        return self.app

    def add_adapter(self):
        os.mkdir(os.path.join(self.sysfs, "hci0"))

    def calls(self):
        path = os.path.join(self.base, "calls")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def labels(self):
        result = []

        def walk(widget):
            if widget.label:
                result.append(widget.label)
            for child in widget.children:
                walk(child)
        walk(self.body)
        return result

    def finish(self):
        callback, args = self.idle.get(timeout=5)
        callback(*args)

    def tick(self):
        for timer, callback in list(self.timers.items()):
            if not callback():
                self.timers.pop(timer, None)

    def assert_empty(self):
        self.assertFalse(self.app.state["available"])
        self.assertEqual(self.labels(), ["No Bluetooth adapter found"])
        self.assertEqual(self.window.statuses[-1], ("No Bluetooth adapter found", False))
        self.assertFalse(self.app.busy)
        self.gtk.Spinner.assert_not_called()

    def test_open_and_scan_show_empty_state_without_calling_bluetoothctl(self):
        open(os.path.join(self.base, "hang"), "w").close()
        start = time.monotonic()
        with mock.patch.object(bt.threading, "Thread") as thread:
            self.open()
            self.assert_empty()
            self.assertTrue(self.window.ready)
            self.app.on_scan()
            self.app.refresh()
            self.assert_empty()
            thread.assert_not_called()
        for scan in (False, True):
            state = bt.collect_state(scan=scan)
            self.assertEqual(state["error"], "No Bluetooth adapter found")
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(self.calls(), [])
        self.assertNotIn(("Refreshing Bluetooth…", False), self.window.statuses)
        self.assertEqual(len(self.timers), 1)

    def test_missing_sysfs_directory(self):
        with mock.patch.dict(os.environ, {"DEMIARCH_BLUETOOTH_SYSFS": os.path.join(self.base, "absent")}):
            self.open()
            self.assert_empty()
        self.assertEqual(self.calls(), [])

    def test_adapter_appearing_refreshes_panel_off_main_thread(self):
        self.open()
        self.tick()
        self.assertEqual(self.calls(), [])
        main = threading.get_ident()
        threads = []
        original = bt.run_ctl

        def record(*args, **kwargs):
            threads.append(threading.get_ident())
            return original(*args, **kwargs)

        self.add_adapter()
        with mock.patch.object(bt, "run_ctl", side_effect=record):
            self.tick()
            self.finish()
        self.assertTrue(self.app.state["available"])
        self.assertEqual(len(self.app.state["devices"]), 1)
        self.assertTrue(threads)
        self.assertNotIn(main, threads)
        self.assertEqual(self.timers, {})

        os.rmdir(os.path.join(self.sysfs, "hci0"))
        self.app.refresh()
        self.assert_empty()
        self.assertEqual(len(self.timers), 1)
        self.app._on_destroy()
        self.assertEqual(self.timers, {})

    def test_hotplug_retries_until_bluez_registers_adapter(self):
        self.open()
        self.add_adapter()
        missing = bt._no_adapter_state()
        with mock.patch.object(bt, "collect_state", return_value=missing) as collect:
            for _ in range(3):
                self.tick()
                self.finish()
                self.assert_empty()
            self.tick()
            self.assertEqual(collect.call_count, 3)
        self.assertTrue(self.timers)

    def test_hung_queries_stop_after_short_timeout(self):
        self.add_adapter()
        open(os.path.join(self.base, "hang"), "w").close()
        self.assertLessEqual(bt.QUERY_TIMEOUT, 3)
        self.assertLessEqual(bt.CTL_TIMEOUT, 5)
        start = time.monotonic()
        with mock.patch.object(bt, "QUERY_TIMEOUT", 0.5):
            state = bt.collect_state(scan=True)
        self.assertLess(time.monotonic() - start, 3)
        self.assertFalse(state["available"])
        self.assertEqual(state["error"], "bluetoothctl timed out")
        self.assertEqual(self.calls(), [["show"]])

    def test_device_query_timeout_skips_remaining_queries(self):
        self.add_adapter()
        responses = [
            (0, "Controller AA:BB:CC:DD:EE:FF (public)\nPowered: yes\n", ""),
            (124, "", "bluetoothctl timed out"),
        ]
        with mock.patch.object(bt, "run_ctl", side_effect=responses) as run:
            state = bt.collect_state()
        self.assertEqual(state["error"], "bluetoothctl timed out")
        self.assertEqual([c.args[0] for c in run.call_args_list], [["show"], ["devices"]])
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["timeout"], bt.QUERY_TIMEOUT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
