#!/usr/bin/env python3
"""Tests for the cursor trails overlay, safety limits and daemon lifecycle (#568)."""
import copy
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
HYPR = ROOT / "core" / "desktops" / "shared" / "hypr"
sys.path.insert(0, str(HYPR))


def in_virtual_display():
    if os.environ.get("CURSOR_TRAILS_TEST_XVFB") == "1":
        return
    if "--inner-xvfb" in sys.argv:
        sys.argv.remove("--inner-xvfb")
        return
    # Always use a private display when Xvfb is available.
    if shutil.which("xvfb-run"):
        env = dict(os.environ, CURSOR_TRAILS_TEST_XVFB="1", GDK_BACKEND="x11",
                   NO_AT_BRIDGE="1")
        os.execvpe("xvfb-run", ["xvfb-run", "-a", "-s", "-screen 0 1280x1024x24",
                               sys.executable, "-B", os.path.abspath(__file__), *sys.argv[1:]], env)


import cursor_trails as ct
import cursor_trails_daemon as daemon


def monitor(ident, name, x, y, width=1920, height=1080, scale=1, transform=0, reserved=None):
    return {"id": ident, "name": name, "x": x, "y": y, "width": width, "height": height,
            "scale": scale, "transform": transform, "reserved": reserved or [0, 0, 0, 0],
            "activeWorkspace": {"id": ident + 1}, "specialWorkspace": {"id": 0}}


def client(monitor_id=0, **values):
    result = {"address": "0x1", "mapped": True, "hidden": False, "monitor": monitor_id,
              "workspace": {"id": monitor_id + 1, "name": str(monitor_id + 1)},
              "at": [0, 0], "size": [400, 400], "class": "editor", "tags": [],
              "fullscreen": 0, "floating": False, "focusHistoryID": 0}
    result.update(values)
    return result


def logical_rect(m):
    w, h = m["width"], m["height"]
    if m.get("transform", 0) % 2:
        w, h = h, w
    return (m["x"], m["y"], round(w / m["scale"]), round(h / m["scale"]))


class FakeIPC:
    def __init__(self):
        self.monitors = [
            monitor(0, "TEST-1", -1280, 0, 2560, 1440, 2),
            monitor(1, "TEST-2", 0, 0, 1200, 2400, 1.25, 1),
        ]
        self.clients = []
        self.active = {}
        self.point = [-100.0, 100.0]
        self.calls = []
        self.fail = False
        self.closed = False

    def request(self, name):
        self.calls.append(name)
        if self.fail:
            raise OSError("test IPC failure")

    def snapshot(self):
        self.request("snapshot")
        return copy.deepcopy((self.monitors, self.clients, self.active))

    def cursor(self):
        self.request("cursorpos")
        return list(self.point)

    def ended(self):
        return self.closed


class FakeView:
    def __init__(self):
        self.frames = []
        self.visible = False
        self.layouts = 0

    def draw(self, items, preset, monitors):
        self.frames.append(copy.deepcopy(items))
        self.visible = True

    def clear(self):
        self.visible = False

    def monitors_changed(self):
        self.layouts += 1
        self.visible = False


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ct-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        for name in ("home", "config", "data", "state", "runtime"):
            (self.base / name).mkdir()
        self.env = {
            "HOME": str(self.base / "home"),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "XDG_CONFIG_HOME": str(self.base / "config"),
            "XDG_DATA_HOME": str(self.base / "data"),
            "XDG_STATE_HOME": str(self.base / "state"),
            "XDG_RUNTIME_DIR": str(self.base / "runtime"),
        }
        self.now = 10.0
        self.cpu = 0.0
        self.battery = False
        self.ipc = FakeIPC()
        self.view = FakeView()

    def save(self, **changes):
        value = ct.default_settings()
        value.update(enabled=True, preset="builtin:particles")
        value.update(changes)
        path = Path(ct.paths(self.env)["settings"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def reduce(self, enabled):
        path = Path(ct.paths(self.env)["reduced_effects"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"enabled": enabled}))

    def controller(self, **settings):
        self.save(**settings)
        c = daemon.Controller(self.ipc, self.view, environ=self.env,
                              clock=lambda: self.now, cpu=lambda: self.cpu,
                              battery=lambda: self.battery, rect_of=logical_rect)
        c.update_battery(self.now)
        c.reload()
        return c

    def advance(self, c, seconds=None, dx=0):
        if seconds is None:
            seconds = 1.0 / c.fps()
        self.now += seconds
        self.ipc.point[0] += dx
        return c.tick()


class ControllerTest(Base):
    def test_default_off(self):
        self.assertIsNone(daemon.load_config(self.env))
        self.assertFalse(daemon.should_run(self.env))
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch("os.fork", side_effect=AssertionError("unexpected process")):
            daemon.sync(self.env)
            self.assertEqual(daemon.main([]), 0)
        self.assertEqual(list((self.base / "runtime").iterdir()), [])

    def test_idle_and_moving_scheduler(self):
        c = self.controller()
        self.assertEqual(c.next_delay(), 0.1)
        self.assertEqual(self.advance(c, 0.1), 0.1)
        self.assertEqual(self.advance(c, 2.0), 0.25)
        self.assertEqual(self.view.frames, [])

        delay = self.advance(c, 0.25, dx=60)
        self.assertAlmostEqual(delay, 1 / 30)
        self.assertEqual(c.state(), {"active": True, "reason": "active", "fps": 30})

        # An early callback cannot render another frame or query the pointer.
        frames, calls = len(self.view.frames), len(self.ipc.calls)
        self.now += 0.001
        c.tick()
        self.assertEqual((len(self.view.frames), len(self.ipc.calls)), (frames, calls))

        for _ in range(30):
            delay = self.advance(c)
            if c.reason == "idle":
                break
        self.assertEqual(c.reason, "idle")
        self.assertFalse(self.view.visible)
        self.assertEqual(c.simulation["items"], [])
        self.assertEqual(delay, 0.1)
        frames = len(self.view.frames)
        self.advance(c, 0.1)
        self.assertEqual(self.advance(c, 2.0), 0.25)
        self.assertEqual(len(self.view.frames), frames)
        self.assertEqual(c.state()["fps"], 0)

    def test_multiple_monitors_and_hotplug(self):
        import demiarch_gtk as dg
        c = self.controller()
        c.rect_of = lambda m: dg.monitor_logical_rect(m)[0]
        self.assertEqual(c.rect_of(self.ipc.monitors[0]), (-1280, 0, 1280, 720))
        self.assertEqual(c.rect_of(self.ipc.monitors[1]), (0, 0, 1920, 960))
        self.advance(c, 0.1, dx=160)
        items = c.simulation["items"]
        left, right = [c.rect_of(m) for m in c.monitors]
        self.assertTrue(any(daemon.contains(left, (p["x"], p["y"])) for p in items))
        self.assertTrue(any(daemon.contains(right, (p["x"], p["y"])) for p in items))

        self.ipc.monitors = [self.ipc.monitors[1]]
        self.ipc.point = [100.0, 100.0]
        c.refresh()
        self.assertEqual([m["name"] for m in c.monitors], ["TEST-2"])
        self.assertFalse(self.view.visible)
        self.assertEqual(c.simulation["cursor"], [100.0, 100.0])

    def test_fullscreen_and_game_gating(self):
        c = self.controller()
        self.advance(c, 0.1, dx=60)
        self.assertTrue(self.view.visible)

        # Fullscreen on the other monitor does not pause this one.
        self.ipc.point = [-100.0, 100.0]
        c.reload()
        c.position = [-100.0, 100.0]
        fullscreen = client(0, fullscreen=2)
        cases = [
            ([client(1, fullscreen=2)], {}, [-100, 100], None),
            ([fullscreen], {}, [-100, 100], "fullscreen"),
            ([fullscreen], fullscreen, [100, 100], "fullscreen"),
            ([client(0, fullscreen=1)], {}, [-100, 100], None),
            ([client(0, fullscreen=True)], {}, [-100, 100], "fullscreen"),
            ([client(0, fullscreen=2, workspace={"id": 9})], {}, [-100, 100], None),
            ([], client(0, tags=["game*"]), [-100, 100], "game"),
            ([], client(0, **{"class": "steam_app_1"}), [-100, 100], "game"),
        ]
        for cls in ("steam_app_123", "gamescope", "Minecraft", "minecraft-launcher", "steam_proton"):
            game = client(0, at=[-200, 0], size=[150, 200], **{"class": cls})
            cases.append(([game], {}, [-100, 100], "game"))
        tagged = client(0, at=[-200, 0], size=[150, 200], tags=["game"])
        cases += [
            ([tagged], {}, [-100, 100], "game"),
            ([tagged], {}, [-300, 100], None),
            ([dict(tagged, hidden=True)], {}, [-100, 100], None),
            ([tagged, client(0, at=[-200, 0], size=[150, 200], floating=True)],
             {}, [-100, 100], None),
        ]
        for clients, active, point, expected in cases:
            with self.subTest(clients=clients, active=active, point=point):
                self.assertEqual(
                    daemon.pause_reason(self.ipc.monitors, clients, active, point, logical_rect),
                    expected)

        self.advance(c, 0.1, dx=50)
        self.ipc.active = client(0, fullscreen=2)
        self.assertIsNone(c.refresh())
        self.assertEqual(c.reason, "fullscreen")
        self.assertFalse(self.view.visible)
        calls = list(self.ipc.calls)
        self.assertIsNone(self.advance(c, 1, dx=50))
        self.assertEqual(calls, self.ipc.calls)

        self.ipc.active = {}
        self.ipc.point = [-200.0, 100.0]
        self.assertIsNotNone(c.refresh())
        self.assertEqual(c.reason, "idle")
        self.assertEqual(c.simulation["items"], [])

        game = client(0, at=[-160, 0], size=[300, 300], tags=["game"])
        self.ipc.clients = [game]
        self.assertIsNotNone(c.refresh())
        self.assertIsNone(self.advance(c, 0.1, dx=60))
        self.assertEqual(c.reason, "game")

    def test_caps_battery_and_cpu(self):
        self.assertEqual(daemon.frame_limit(30), 30)
        self.assertEqual(daemon.frame_limit(60), 60)
        self.assertEqual(daemon.frame_limit(120), 30)
        self.assertEqual(daemon.frame_limit(60, battery=True), 20)
        self.assertEqual(daemon.frame_limit(10, battery=True), 10)
        self.assertEqual(daemon.frame_limit(60, throttled=True), 30)

        c = self.controller(fps=60, overrides={"amount": 100, "fade": 2000})
        self.assertAlmostEqual(self.advance(c, 0.1, dx=100), 1 / 60)
        for _ in range(3):
            self.advance(c, dx=500)
        self.assertEqual(len(c.simulation["items"]), 120)
        expired = [dict(c.simulation["items"][0], age_ms=2000)]
        self.assertEqual(daemon.bounded_particles(expired), [])

        self.battery = True
        self.advance(c, 5.0, dx=50)
        self.assertEqual(c.fps(), 20)

        guard = daemon.CPUGuard(0, 0)
        guard.sample(2.9, 2.0)
        self.assertFalse(guard.throttled)
        guard = daemon.CPUGuard(0, 0)
        guard.sample(3, 0.18)
        self.assertTrue(guard.throttled)
        self.assertFalse(guard.paused)
        guard.sample(6, 0.36)
        self.assertTrue(guard.paused)

        c.guard = daemon.CPUGuard(self.now, self.cpu)
        self.cpu += 0.3
        self.advance(c, 3.0, dx=50)
        self.assertTrue(c.guard.throttled)
        self.assertEqual(c.fps(), 10)
        self.cpu += 0.3
        self.assertIsNone(self.advance(c, 3.0, dx=50))
        self.assertEqual(c.reason, "cpu-limit")
        self.assertFalse(self.view.visible)
        c.reload(reset_cpu=True)
        self.assertEqual(c.reason, "idle")

    def test_power_supply_ignores_peripheral_batteries(self):
        root = self.base / "power"
        root.mkdir()

        def supply(name, **values):
            path = root / name
            path.mkdir(exist_ok=True)
            for key, value in values.items():
                (path / key).write_text(value)

        supply("mouse", type="Battery", scope="Device", status="Discharging")
        self.assertFalse(daemon.on_battery(str(root)))
        supply("battery", type="Battery", status="Discharging")
        supply("ac", type="Mains", online="0")
        self.assertTrue(daemon.on_battery(str(root)))
        supply("ac", online="1")
        self.assertFalse(daemon.on_battery(str(root)))

    def test_reduced_effects_and_lifecycle(self):
        spec = importlib.util.spec_from_file_location("trail_hypr_settings", HYPR / "hyprland-settings.py")
        settings = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(settings)
        self.save()
        running = {"value": True}

        def stop(_env=None):
            running["value"] = False

        def start(_env=None):
            running["value"] = True

        with mock.patch.object(daemon, "daemon_status",
                               side_effect=lambda env=None: {
                                   "running": running["value"],
                                   "pid": 123 if running["value"] else None}), \
                mock.patch.object(daemon, "stop", side_effect=stop) as stopped, \
                mock.patch.object(daemon, "start", side_effect=start) as started, \
                mock.patch.object(daemon, "_signal"), \
                mock.patch.object(settings, "reload_hyprland", return_value=True), \
                mock.patch.object(settings, "reload_bar", return_value=True):
            settings.set_reduced_effects(True, self.env)
            self.assertEqual(stopped.call_count, 1)
            self.assertTrue(json.loads(Path(ct.paths(self.env)["settings"]).read_text())["enabled"])
            self.assertEqual(ct.status(self.env)["reason"], "reduced-effects")
            settings.set_reduced_effects(False, self.env)
            self.assertEqual(started.call_count, 1)

            args = ct.parser().parse_args(["off", "--dry-run"])
            ct.change_settings(args, self.env)
            self.assertTrue(running["value"])
            ct.change_settings(ct.parser().parse_args(["off"]), self.env)
            self.assertFalse(running["value"])
            ct.change_settings(ct.parser().parse_args(["on"]), self.env)
            self.assertTrue(running["value"])

        c = self.controller()
        self.advance(c, 0.1, dx=80)
        self.reduce(True)
        self.assertIsNone(c.reload())
        self.assertTrue(c.ended)
        self.assertFalse(self.view.visible)

    def test_default_ribbon_and_shutdown(self):
        c = self.controller(preset="builtin:ribbon")
        self.assertEqual(c.reason, "idle")
        self.assertEqual(c.next_delay(), daemon.IDLE_FAST)
        self.advance(c, 0.1, dx=60)
        self.assertEqual(c.simulation["mode"], "ribbon")
        self.assertTrue(self.view.visible)
        self.save()
        c.reload()
        self.advance(c, 0.1, dx=80)
        self.ipc.fail = True
        self.assertEqual(self.advance(c, 0.1, dx=20), 1.0)
        self.assertFalse(self.view.visible)
        self.assertEqual(c.reason, "ipc-error")
        self.ipc.fail = False
        self.advance(c, 1.0)
        self.assertEqual(c.reason, "idle")
        self.ipc.fail = True
        self.ipc.closed = True
        self.assertIsNone(self.advance(c, 0.1))
        self.assertTrue(c.ended)

    def test_login_starts_only_when_enabled(self):
        lua = shutil.which("lua")
        if not lua:
            self.skipTest("lua is not installed")
        script = r"""
local callback
hl = setmetatable({}, {__index=function(_, key)
  if key == "on" then return function(_, fn) callback=fn end end
  if key == "exec_cmd" then return function(command) print(command) end end
  return function() end
end})
dofile(arg[1])
callback()
"""
        env = dict(self.env, DEMIARCH_ROOT=str(ROOT / "core"))

        def login():
            harness = self.base / "login.lua"
            harness.write_text(script)
            result = subprocess.run(
                [lua, str(harness), str(HYPR / "autostart.lua")],
                env=env, text=True, capture_output=True, check=True)
            return [line for line in result.stdout.splitlines() if "cursor_trails_daemon.py" in line]

        self.assertEqual(login(), [])
        self.save()
        self.assertEqual(len(login()), 1)
        self.reduce(True)
        self.assertEqual(login(), [])
        self.reduce(False)
        self.save(enabled=False)
        self.assertEqual(login(), [])


class FakeLayer(SimpleNamespace):
    def __init__(self):
        self.calls = []
        values = dict(
            Layer=SimpleNamespace(OVERLAY="overlay"),
            KeyboardMode=SimpleNamespace(NONE="none"),
            Edge=SimpleNamespace(TOP="top", BOTTOM="bottom", LEFT="left", RIGHT="right"),
        )
        for name in ("init_for_window", "set_layer", "set_namespace", "set_exclusive_zone",
                     "set_keyboard_mode", "set_monitor", "set_anchor"):
            values[name] = lambda *args, _name=name: self.calls.append((_name, *args))
        super().__init__(**values)


class MockSocket:
    """Minimal Unix-socket implementation of the two Hyprland IPC channels."""

    def __init__(self, env, ipc):
        env["HYPRLAND_INSTANCE_SIGNATURE"] = "test"
        self.directory = Path(env["XDG_RUNTIME_DIR"]) / "hypr" / "test"
        self.directory.mkdir(parents=True)
        self.ipc = ipc
        self.running = True
        self.listeners = []
        self.peers = []
        self.requests = []
        for name, handler in ((".socket.sock", self.command), (".socket2.sock", self.event)):
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.bind(str(self.directory / name))
            sock.listen(16)
            sock.settimeout(0.1)
            self.listeners.append(sock)
            threading.Thread(target=self.serve, args=(sock, handler), daemon=True).start()

    def serve(self, sock, handler):
        while self.running:
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            handler(conn)

    def command(self, conn):
        with conn:
            conn.settimeout(1)
            try:
                name = conn.recv(1024).decode().removeprefix("j/")
            except OSError:
                return
            self.requests.append(name)
            values = {
                "monitors": self.ipc.monitors,
                "clients": self.ipc.clients,
                "activewindow": self.ipc.active,
                "cursorpos": {"x": self.ipc.point[0], "y": self.ipc.point[1]},
            }
            conn.sendall(json.dumps(values[name]).encode())

    def event(self, conn):
        self.peers.append(conn)

    def emit(self, text):
        for peer in self.peers:
            peer.sendall(text.encode())

    def close(self):
        self.running = False
        for sock in self.listeners + self.peers:
            try:
                sock.close()
            except OSError:
                pass


class GTKTest(Base):
    @classmethod
    def setUpClass(cls):
        try:
            import cairo
            import demiarch_gtk as dg
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK3 or Cairo is unavailable: {error}")
        initialized = dg.Gtk.init_check()
        if isinstance(initialized, tuple):
            initialized = initialized[0]
        if not initialized:
            raise unittest.SkipTest("no display is available")
        cls.dg = dg
        cls.cairo = cairo

    def pump(self, predicate=None, timeout=2.0):
        deadline = time.monotonic() + timeout
        context = self.dg.GLib.MainContext.default()
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            if predicate is not None and predicate():
                return True
            time.sleep(0.005)
        return bool(predicate()) if predicate is not None else True

    def test_layer_shell_construction_remapping_and_rendering(self):
        layer = FakeLayer()
        view = daemon.OverlayView(self.dg, layer, self.cairo, self.env)
        self.addCleanup(view.monitors_changed)
        preset = ct.load_file(os.path.join(ct.BUILTIN_DIR, "particles.json"))
        preset["particles"]["density"] = 40
        monitors = [
            monitor(0, "TEST-1", -300, 0, 300, 300),
            monitor(1, "TEST-2", 0, 0, 600, 600),
        ]
        state = ct.simulate(preset, [[-80, 100], [80, 100]], 33)
        view.draw(state["items"], preset, monitors)
        self.assertEqual(set(view.windows), {0, 1})
        for name, expected in (
            ("set_layer", "overlay"),
            ("set_exclusive_zone", -1),
            ("set_keyboard_mode", "none"),
        ):
            calls = [call for call in layer.calls if call[0] == name]
            self.assertEqual(len(calls), 2)
            self.assertTrue(all(call[2] == expected for call in calls))
        anchor_calls = [call for call in layer.calls if call[0] == "set_anchor"]
        self.assertEqual(len(anchor_calls), 8)
        self.assertEqual({call[2] for call in anchor_calls}, {"top", "bottom", "left", "right"})
        self.assertTrue(all(call[3] is True for call in anchor_calls))

        for record in view.windows.values():
            win = record["window"]
            self.assertTrue(win.get_visible())
            self.assertFalse(win.get_accept_focus())
            self.assertTrue(win.get_window().get_pass_through())

        win = view.windows[1]["window"]
        regions = []
        original = self.cairo.Region

        def record_region(*args):
            region = original(*args)
            regions.append(region)
            return region

        proxy = mock.Mock(wraps=self.cairo)
        proxy.Region.side_effect = record_region
        view.clear()
        self.assertFalse(win.get_visible())
        view.cairo = proxy
        view.draw(state["items"], preset, monitors)
        view.cairo = self.cairo
        self.assertTrue(win.get_visible())
        self.assertGreaterEqual(len(regions), 2)
        self.assertTrue(all(region.is_empty() for region in regions))

        for shape in ("dot", "star", "spark", "ember"):
            preset = copy.deepcopy(preset)
            preset["particles"]["shape"] = shape
            view.draw(state["items"], preset, monitors)
            record = view.windows[1]
            surface = self.cairo.ImageSurface(self.cairo.FORMAT_ARGB32, 600, 600)
            ctx = self.cairo.Context(surface)
            view._draw(record, record["window"], ctx)
            self.assertTrue(any(bytes(surface.get_data())))
            before = len(view.cache)
            view._draw(record, record["window"], ctx)
            self.assertEqual(len(view.cache), before)

        view.clear()
        self.assertTrue(all(not r["window"].get_visible() for r in view.windows.values()))
        view.monitors_changed()
        self.assertEqual(view.windows, {})

    def test_service_with_mocked_hyprland_and_file_changes(self):
        self.save()
        self.ipc.monitors = [monitor(0, "TEST-1", 0, 0, 800, 600)]
        self.ipc.point = [100.0, 100.0]
        ipc_server = MockSocket(self.env, self.ipc)
        self.addCleanup(ipc_server.close)
        view = daemon.OverlayView(self.dg, FakeLayer(), self.cairo, self.env)
        service = daemon.Service(self.dg, daemon.Hyprland(self.env), view, self.env)
        self.addCleanup(service.stop)
        service.begin()
        self.assertTrue(self.pump(lambda: bool(ipc_server.peers)))

        self.ipc.point = [220.0, 120.0]
        self.assertTrue(self.pump(lambda: bool(view.windows and view.windows[0]["window"].get_visible())))

        self.ipc.active = client(0, fullscreen=2)
        # The event may already have been read before changing the mocked state.
        ipc_server.emit("activewindow>>editor,Editor\n")
        self.assertTrue(self.pump(lambda: service.controller.reason == "fullscreen"))
        self.assertEqual(service.timer, 0)
        self.assertTrue(all(not r["window"].get_visible() for r in view.windows.values()))

        self.ipc.active = {}
        ipc_server.emit("fullscreen>>0\n")
        self.assertTrue(self.pump(lambda: service.controller.reason == "idle"))
        self.assertNotEqual(service.timer, 0)

        path = Path(daemon.theme_path(self.env))
        path.parent.mkdir(parents=True, exist_ok=True)
        ct._atomic_write(str(path), "@define-color primary #123456;\n")
        self.assertTrue(self.pump(lambda: view.theme == "#123456"))

        self.save(preset="builtin:ribbon")
        self.assertTrue(self.pump(
            lambda: (service.controller.config or {}).get("id") == "builtin:ribbon"))
        self.assertEqual(service.controller.reason, "idle")
        self.assertNotEqual(service.timer, 0)

        self.reduce(True)
        self.assertTrue(self.pump(lambda: service.closed))

    def test_compositor_disconnect_stops_service(self):
        self.save()
        self.ipc.monitors = [monitor(0, "TEST-1", 0, 0, 800, 600)]
        self.ipc.point = [100.0, 100.0]
        server = MockSocket(self.env, self.ipc)
        self.addCleanup(server.close)
        view = daemon.OverlayView(self.dg, FakeLayer(), self.cairo, self.env)
        service = daemon.Service(self.dg, daemon.Hyprland(self.env), view, self.env)
        self.addCleanup(service.stop)
        service.begin()
        self.assertTrue(self.pump(lambda: bool(server.peers)))
        peer = server.peers[0]
        peer.shutdown(socket.SHUT_RDWR)
        self.assertTrue(self.pump(lambda: service.closed))


class CapturePauseMixin:
    def start_capture_process(self):
        script = self.base / "magic-lamp.py"
        script.write_text("import time\ntime.sleep(30)\n")
        proc = subprocess.Popen([sys.executable, "-B", str(script)])

        def cleanup():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=3)

        self.addCleanup(cleanup)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if daemon._is_magic_lamp(proc.pid):
                break
            time.sleep(0.005)
        self.assertTrue(daemon._is_magic_lamp(proc.pid))
        return proc

    def set_capture_pause(self, pid):
        Path(daemon.capture_pause_path(self.env)).write_text(f"{pid}\n")

    def clear_capture_pause(self):
        Path(daemon.capture_pause_path(self.env)).unlink()


class CapturePauseTest(CapturePauseMixin, Base):
    def test_capture_hides_trails_and_periodic_check_resumes(self):
        c = self.controller()
        self.advance(c, 0.1, dx=60)
        self.assertTrue(self.view.visible)
        proc = self.start_capture_process()
        self.set_capture_pause(proc.pid)
        self.assertEqual(c.tick(), 0.2)
        self.assertEqual(c.reason, "capture")
        self.assertFalse(self.view.visible)
        self.assertEqual(c.simulation["items"], [])
        self.assertEqual(c.refresh(), 0.2)
        self.assertEqual(c.next_delay(), 0.2)

        self.clear_capture_pause()
        self.assertIsNotNone(self.advance(c, 0.2))
        self.assertEqual(c.reason, "idle")
        self.advance(c, 0.1, dx=60)
        self.assertEqual(c.reason, "active")
        self.assertTrue(self.view.visible)

    def test_stale_pause_from_dead_process_is_ignored(self):
        proc = self.start_capture_process()
        c = self.controller()
        self.set_capture_pause(proc.pid)
        self.assertTrue(daemon.capture_pause_active(self.env))
        self.assertEqual(c.tick(), 0.2)
        proc.terminate()
        proc.wait(timeout=3)
        self.assertFalse(daemon.capture_pause_active(self.env))
        self.assertIsNotNone(self.advance(c, 0.2))
        self.assertEqual(c.reason, "idle")
        self.advance(c, 0.1, dx=60)
        self.assertTrue(self.view.visible)

        Path(daemon.capture_pause_path(self.env)).write_text("not a pid")
        self.assertFalse(daemon.capture_pause_active(self.env))

    def test_capture_resume_preserves_other_pause_reasons(self):
        c = self.controller()
        proc = self.start_capture_process()
        self.set_capture_pause(proc.pid)
        c.reload()
        self.assertEqual(c.reason, "capture")
        self.ipc.active = client(0, fullscreen=2)
        self.clear_capture_pause()
        self.assertIsNone(c.tick())
        self.assertEqual(c.reason, "fullscreen")
        self.assertFalse(self.view.visible)


class CaptureSignalTest(CapturePauseMixin, Base):
    pump = GTKTest.pump

    @classmethod
    def setUpClass(cls):
        GTKTest.setUpClass.__func__(cls)

    def test_signal_pauses_and_resumes_idle_service_immediately(self):
        import signal
        self.save()
        self.ipc.monitors = [monitor(0, "TEST-1", 0, 0, 800, 600)]
        self.ipc.point = [100.0, 100.0]
        server = MockSocket(self.env, self.ipc)
        self.addCleanup(server.close)
        view = daemon.OverlayView(self.dg, FakeLayer(), self.cairo, self.env)
        service = daemon.Service(self.dg, daemon.Hyprland(self.env), view, self.env)
        previous = signal.getsignal(daemon.CAPTURE_PAUSE_SIGNAL)
        self.addCleanup(service.stop)
        service.begin()
        self.assertTrue(self.pump(lambda: bool(server.peers)))
        proc = self.start_capture_process()

        # A fullscreen daemon has no timer, so only the signal can wake it immediately.
        for fullscreen in (False, True):
            with self.subTest(fullscreen=fullscreen):
                if fullscreen:
                    self.ipc.active = client(0, fullscreen=2)
                    service.refresh()
                    self.assertEqual(service.controller.reason, "fullscreen")
                    self.assertEqual(service.timer, 0)
                else:
                    self.assertEqual(service.controller.reason, "idle")
                self.set_capture_pause(proc.pid)
                os.kill(os.getpid(), daemon.CAPTURE_PAUSE_SIGNAL)
                self.assertTrue(self.pump(
                    lambda: service.controller.reason == "capture", timeout=0.5))
                self.assertEqual(daemon._read_runtime(service.files[1])["reason"], "capture")
                self.assertNotEqual(service.timer, 0)
                self.assertTrue(all(not r["window"].get_visible()
                                    for r in view.windows.values()))

                self.clear_capture_pause()
                os.kill(os.getpid(), daemon.CAPTURE_PAUSE_SIGNAL)
                expected = "fullscreen" if fullscreen else "idle"
                self.assertTrue(self.pump(
                    lambda: service.controller.reason == expected, timeout=0.5))

        service.stop()
        self.assertEqual(signal.getsignal(daemon.CAPTURE_PAUSE_SIGNAL), previous)


if __name__ == "__main__":
    in_virtual_display()
    unittest.main(verbosity=1)
