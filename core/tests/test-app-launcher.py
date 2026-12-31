#!/usr/bin/env python3
"""Tests for the native GTK3 + gtk-layer-shell app launcher (app-launcher.py + launcher.sh)."""

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

os.environ["DEMIARCH_NO_GTK"] = "1"

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HYPR_DIR = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr")
APP_LAUNCHER_PATH = os.path.join(HYPR_DIR, "app-launcher.py")
LAUNCHER_SH_PATH = os.path.join(HYPR_DIR, "launcher.sh")


def _load_module():
    spec = importlib.util.spec_from_file_location("app_launcher", APP_LAUNCHER_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["app_launcher"] = mod
    spec.loader.exec_module(mod)
    return mod


mod = _load_module()


def _write_desktop(directory, rel_path, body):
    full = os.path.join(directory, rel_path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(body)
    return full


class TestDesktopDiscovery(unittest.TestCase):
    def test_parses_filters_and_deduplicates_xdg_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_apps = os.path.join(tmp, "user", "applications")
            sys_apps = os.path.join(tmp, "sys", "applications")
            os.makedirs(user_apps)
            os.makedirs(sys_apps)

            # System app overridden by user app of the same ID
            _write_desktop(
                sys_apps,
                "firefox.desktop",
                "[Desktop Entry]\nType=Application\nName=Firefox System\nExec=firefox %u\n",
            )
            _write_desktop(
                user_apps,
                "firefox.desktop",
                "[Desktop Entry]\nType=Application\nName=Firefox User\n"
                "GenericName=Web Browser\nKeywords=web;internet;\nExec=firefox --private %u\n",
            )

            # System app masked by user Hidden=true
            _write_desktop(
                sys_apps,
                "masked.desktop",
                "[Desktop Entry]\nType=Application\nName=Masked App\nExec=masked\n",
            )
            _write_desktop(
                user_apps,
                "masked.desktop",
                "[Desktop Entry]\nType=Application\nName=Masked App\nExec=masked\nHidden=true\n",
            )

            # NoDisplay=true skipped
            _write_desktop(
                sys_apps,
                "nodisplay.desktop",
                "[Desktop Entry]\nType=Application\nName=NoDisplay\nExec=nd\nNoDisplay=true\n",
            )

            # Type=Link skipped
            _write_desktop(
                sys_apps,
                "link.desktop",
                "[Desktop Entry]\nType=Link\nName=Docs\nURL=https://example.com\n",
            )

            # TryExec present vs missing
            _write_desktop(
                sys_apps,
                "present.desktop",
                "[Desktop Entry]\nType=Application\nName=Present\n"
                "TryExec=existing-bin\nExec=existing-bin\n",
            )
            _write_desktop(
                sys_apps,
                "missing.desktop",
                "[Desktop Entry]\nType=Application\nName=Missing\n"
                "TryExec=nonexistent-bin\nExec=nonexistent-bin\n",
            )

            # OnlyShowIn / NotShowIn
            _write_desktop(
                sys_apps,
                "only-hypr.desktop",
                "[Desktop Entry]\nType=Application\nName=Hypr Tool\n"
                "Exec=hyprtool\nOnlyShowIn=Hyprland;\n",
            )
            _write_desktop(
                sys_apps,
                "only-kde.desktop",
                "[Desktop Entry]\nType=Application\nName=KDE Tool\n"
                "Exec=kdetool\nOnlyShowIn=KDE;\n",
            )
            _write_desktop(
                sys_apps,
                "not-hypr.desktop",
                "[Desktop Entry]\nType=Application\nName=Not Hypr\n"
                "Exec=nothypr\nNotShowIn=Hyprland;\n",
            )

            # Subdirectory desktop-file ID
            _write_desktop(
                sys_apps,
                os.path.join("sub", "nested.desktop"),
                "[Desktop Entry]\nType=Application\nName=Nested App\nExec=nested\n",
            )

            def fake_which(cmd):
                return f"/usr/bin/{cmd}" if cmd == "existing-bin" else None

            apps = mod.discover_apps(
                app_dirs=[user_apps, sys_apps],
                env={"XDG_CURRENT_DESKTOP": "Hyprland"},
                which_fn=fake_which,
            )
            by_id = {a.desktop_id: a for a in apps}

            self.assertEqual(
                set(by_id.keys()),
                {"firefox.desktop", "present.desktop", "only-hypr.desktop", "sub-nested.desktop",
                 "demiarch-launcher-settings.desktop"},
            )
            self.assertEqual(by_id["firefox.desktop"].name, "Firefox User")
            self.assertEqual(by_id["firefox.desktop"].keywords, ("web", "internet"))


class TestExecAndLaunch(unittest.TestCase):
    def test_strips_xdg_field_codes_and_expands_percent(self):
        app = mod.DesktopApp(
            desktop_id="editor.desktop",
            name="My Editor",
            exec_raw='editor --new-window --title=%c --desktop=%k --uri=%u %F %i --fmt=100%%',
            file_path="/usr/share/applications/editor.desktop",
        )
        argv = mod.expand_exec_command(app)
        self.assertEqual(
            argv,
            [
                "editor",
                "--new-window",
                "--title=My Editor",
                "--desktop=/usr/share/applications/editor.desktop",
                "--uri=",
                "--fmt=100%",
            ],
        )

    def test_terminal_true_wraps_with_ghostty(self):
        app = mod.DesktopApp(
            desktop_id="btop.desktop",
            name="btop++",
            exec_raw="btop --utf-force",
            terminal=True,
        )
        argv = mod.expand_exec_command(
            app,
            which_fn=lambda name: "/usr/bin/ghostty" if name == "ghostty" else None,
            env={},
        )
        self.assertEqual(argv, ["/usr/bin/ghostty", "-e", "btop", "--utf-force"])

    def test_sanitized_child_env_strips_layer_shell_preload(self):
        env_only = mod.sanitized_child_env(
            anchor="southwest",
            base_env={"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so.0", "PATH": "/usr/bin"},
        )
        self.assertNotIn("LD_PRELOAD", env_only)
        self.assertEqual(env_only["DEMIARCH_ROFI_ANCHOR"], "southwest")

        env_mixed = mod.sanitized_child_env(
            anchor="center",
            base_env={
                "LD_PRELOAD": "/usr/lib/libfoo.so:/usr/lib/libgtk-layer-shell.so:/usr/lib/libbar.so",
                "PATH": "/usr/bin",
            },
        )
        self.assertEqual(env_mixed["LD_PRELOAD"], "/usr/lib/libfoo.so:/usr/lib/libbar.so")
        self.assertEqual(env_mixed["DEMIARCH_ROFI_ANCHOR"], "center")

    def test_launch_app_uses_detached_popen_and_sanitized_env(self):
        captured = {}

        def fake_popen(argv, **kwargs):
            captured["argv"] = argv
            captured["kwargs"] = kwargs
            return object()

        app = mod.DesktopApp(
            desktop_id="demo.desktop",
            name="Demo",
            exec_raw="demo-bin %U",
        )
        ok = mod.launch_app(
            app,
            anchor="southwest",
            popen_fn=fake_popen,
            base_env={"LD_PRELOAD": "/usr/lib/libgtk-layer-shell.so", "HOME": "/tmp"},
        )
        self.assertTrue(ok)
        self.assertEqual(captured["argv"], ["demo-bin"])
        self.assertTrue(captured["kwargs"]["start_new_session"])
        self.assertTrue(captured["kwargs"]["close_fds"])
        self.assertEqual(captured["kwargs"]["stdin"], subprocess.DEVNULL)
        self.assertEqual(captured["kwargs"]["stdout"], subprocess.DEVNULL)
        self.assertEqual(captured["kwargs"]["stderr"], subprocess.DEVNULL)
        self.assertNotIn("LD_PRELOAD", captured["kwargs"]["env"])
        self.assertEqual(captured["kwargs"]["env"]["DEMIARCH_ROFI_ANCHOR"], "southwest")


class TestRankingAndGeometry(unittest.TestCase):
    def test_search_ranking_priority(self):
        apps = [
            mod.DesktopApp("z.desktop", "Zeta", "zeta", comment="mentions code in comment"),
            mod.DesktopApp("k.desktop", "Kilo", "kilo", keywords=("code", "dev")),
            mod.DesktopApp("g.desktop", "Giga", "giga", generic_name="Code Runner"),
            mod.DesktopApp("v.desktop", "Visual Studio Code", "vscode"),
            mod.DesktopApp("c.desktop", "CodeBlocks", "codeblocks"),
            mod.DesktopApp("a.desktop", "Alpha", "alpha"),
        ]
        ranked = [a.name for a in mod.rank_apps(apps, "code")]
        self.assertEqual(
            ranked,
            ["CodeBlocks", "Visual Studio Code", "Giga", "Kilo", "Zeta"],
        )

        # Empty query sorts alphabetically
        all_sorted = [a.name for a in mod.rank_apps(apps, "")]
        self.assertEqual(
            all_sorted,
            ["Alpha", "CodeBlocks", "Giga", "Kilo", "Visual Studio Code", "Zeta"],
        )

    def test_anchor_geometry(self):
        radii_c, edges_c, bottom_c = mod.frame_geometry_for_anchor("center")
        self.assertEqual(radii_c, (10.0, 10.0, 10.0, 10.0))
        self.assertTrue(all(edges_c.values()))
        self.assertFalse(bottom_c)

        radii_sw, edges_sw, bottom_sw = mod.frame_geometry_for_anchor("southwest")
        self.assertEqual(radii_sw, (0.0, 10.0, 0.0, 0.0))
        self.assertFalse(edges_sw["left"])
        self.assertFalse(edges_sw["bottom"])
        self.assertTrue(edges_sw["top"] and edges_sw["right"])
        self.assertTrue(bottom_sw)


class TestLauncherShellContract(unittest.TestCase):
    def _make_mock_env(self, tmp):
        hypr = os.path.join(tmp, "hypr")
        bin_dir = os.path.join(tmp, "bin")
        rt_dir = os.path.join(tmp, "run")
        os.makedirs(hypr)
        os.makedirs(bin_dir)
        os.makedirs(rt_dir)

        shutil.copy2(LAUNCHER_SH_PATH, os.path.join(hypr, "launcher.sh"))
        # Stub app-launcher.py that records args + DEMIARCH_ROFI_ANCHOR and optionally sleeps
        stub = os.path.join(hypr, "app-launcher.py")
        with open(stub, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env python3\n"
                "import os, sys, time\n"
                "log = os.environ['MOCK_LOG']\n"
                "with open(log, 'w') as f:\n"
                "    f.write(f\"anchor={os.environ.get('DEMIARCH_ROFI_ANCHOR', '')}\\n\")\n"
                "    f.write('argv=' + ' '.join(sys.argv[1:]) + '\\n')\n"
                "if os.environ.get('MOCK_STAY_ALIVE') == '1':\n"
                "    pf = os.path.join(os.environ['XDG_RUNTIME_DIR'], f'demiarch-app-launcher.{os.getuid()}.pid')\n"
                "    with open(pf, 'w') as f: f.write(f'{os.getpid()}\\n')\n"
                "    time.sleep(30)\n"
            )
        os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR)

        env = dict(os.environ)
        env["XDG_RUNTIME_DIR"] = rt_dir
        env["MOCK_LOG"] = os.path.join(tmp, "mock.log")
        return os.path.join(hypr, "launcher.sh"), env

    def test_cli_flags_and_anchor_propagation(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher, env = self._make_mock_env(tmp)

            res = subprocess.run([launcher], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(env["MOCK_LOG"], encoding="utf-8") as fh:
                data = fh.read()
            self.assertIn("anchor=center", data)
            self.assertIn("--daemon --open --anchor center", data)

            res = subprocess.run(
                [launcher, "--anchor", "southwest"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(env["MOCK_LOG"], encoding="utf-8") as fh:
                data = fh.read()
            self.assertIn("anchor=southwest", data)
            self.assertIn("--daemon --open --anchor southwest", data)

            res = subprocess.run(
                [launcher, "--anchor", "bogus"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0)
            self.assertIn("unknown anchor 'bogus'", res.stderr)
            with open(env["MOCK_LOG"], encoding="utf-8") as fh:
                data = fh.read()
            self.assertIn("anchor=center", data)
            self.assertIn("--daemon --open --anchor center", data)

    def test_toggle_on_repress_closes_running_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher, env = self._make_mock_env(tmp)
            env_stay = dict(env, MOCK_STAY_ALIVE="1")

            proc = subprocess.Popen([launcher, "--anchor", "southwest"], env=env_stay)
            try:
                pidfile = os.path.join(
                    env["XDG_RUNTIME_DIR"], f"demiarch-app-launcher.{os.getuid()}.pid"
                )
                deadline = time.time() + 3.0
                while time.time() < deadline and not os.path.exists(pidfile):
                    time.sleep(0.05)
                self.assertTrue(os.path.exists(pidfile), "mock launcher did not write pidfile")

                # launcher.sh running should return 0
                running_res = subprocess.run([launcher, "running"], env=env, check=False)
                self.assertEqual(running_res.returncode, 0)

                # Second press toggles it closed and exits 0
                toggle_res = subprocess.run([launcher], env=env, check=False)
                self.assertEqual(toggle_res.returncode, 0)

                proc.wait(timeout=3.0)
                self.assertFalse(os.path.exists(pidfile))
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_profiles_link_app_launcher(self):
        for profile in ("floating", "tiling"):
            conf = os.path.join(REPO_ROOT, "core", "desktops", profile, "profile.conf")
            with open(conf, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn(
                "shared/hypr/app-launcher.py:hypr/app-launcher.py",
                text,
                f"{profile}/profile.conf missing app-launcher.py link",
            )

    def test_autostart_prewarms_launcher_daemon(self):
        autostart = os.path.join(HYPR_DIR, "autostart.lua")
        with open(autostart, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('hl.exec_cmd(home .. "/.config/hypr/launcher.sh --daemon")', text)


class TestHeadlessXvfbRender(unittest.TestCase):
    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_renders_center_and_southwest_with_zero_gtk_criticals(self):
        script = (
            "import importlib.util, os, sys\n"
            "spec = importlib.util.spec_from_file_location('al', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "sys.modules['al'] = m\n"
            "spec.loader.exec_module(m)\n"
            "import gi; gi.require_version('Gtk', '3.0')\n"
            "from gi.repository import GLib, Gtk\n"
            "apps = [\n"
            "    m.DesktopApp('a.desktop', 'Ghostty', 'ghostty', generic_name='Terminal'),\n"
            "    m.DesktopApp('b.desktop', 'Firefox', 'firefox', generic_name='Web Browser'),\n"
            "]\n"
            "for anchor in ('center', 'southwest'):\n"
            "    win = m.create_launcher_window(anchor=anchor, apps=apps)\n"
            "    win.show_all()\n"
            "    win.entry.set_text('term')\n"
            "    assert len(win.filtered_apps) == 1 and win.filtered_apps[0].name == 'Ghostty'\n"
            "    GLib.timeout_add(80, lambda w=win: (w.dismiss(), False)[1])\n"
            "    Gtk.main()\n"
            "print('RENDER_OK')\n"
        )
        env = dict(os.environ)
        env.pop("DEMIARCH_NO_GTK", None)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", sys.executable, "-c", script, APP_LAUNCHER_PATH],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stderr: {res.stderr}")
        self.assertIn("RENDER_OK", res.stdout)
        self.assertNotIn("Gtk-CRITICAL", res.stderr)
        self.assertNotIn("Gdk-CRITICAL", res.stderr)


def _css_rules(css):
    import re
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        yield " ".join(m.group(1).split()), m.group(2)


class TestLauncherSingleHighlight(unittest.TestCase):
    def test_hover_never_paints_an_unselected_row(self):
        css = mod.build_launcher_css(mod.load_palette())
        hover = [
            (part.strip(), body)
            for sel, body in _css_rules(css)
            for part in sel.split(",")
            if "launcher-row" in part and ":hover" in part
        ]
        self.assertTrue(hover, "expected launcher row hover rules")
        for part, _body in hover:
            self.assertIn(":selected", part, f"hover rule {part!r} can highlight an unselected row")

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_hovered_unselected_row_is_not_highlighted_and_pointer_selects(self):
        script = r"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("al", sys.argv[1])
m = importlib.util.module_from_spec(spec)
sys.modules["al"] = m
import gi; gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
spec.loader.exec_module(m)
from gi.repository import Gdk, GLib, Gtk

apps = [
    m.DesktopApp("a.desktop", "Ghostty", "ghostty", generic_name="Terminal"),
    m.DesktopApp("b.desktop", "Firefox", "firefox", generic_name="Web Browser"),
    m.DesktopApp("c.desktop", "Files", "org.gnome.Nautilus", generic_name="File Manager"),
]
win = m.create_launcher_window(anchor="center", apps=apps)
win.show_all()
frame = win.get_child() if not hasattr(win, "listbox") else win

def find_listbox(w):
    if isinstance(w, Gtk.ListBox):
        return w
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            found = find_listbox(c)
            if found is not None:
                return found
    return None

listbox = find_listbox(win)
assert listbox is not None

def rows():
    return [r for r in listbox.get_children() if isinstance(r, Gtk.ListBoxRow)]

def sample():
    w, h = win.get_allocation().width, win.get_allocation().height
    img = Gdk.pixbuf_get_from_window(win.get_window(), 0, 0, w, h)
    px = img.get_pixels(); rs = img.get_rowstride(); nc = img.get_n_channels()
    out = []
    for r in rows():
        tx, ty = r.translate_coordinates(win, 0, 0)
        a = r.get_allocation()
        o = (ty + a.height // 2) * rs + (tx + a.width - 8) * nc
        out.append(tuple(px[o:o + 3]))
    return out

class P:
    def __init__(self, x, y):
        self.x_root = x
        self.y_root = y

def selected_index():
    sel = listbox.get_selected_row()
    return rows().index(sel) if sel in rows() else -1

def step1():
    rs = rows()
    assert len(rs) == 3, len(rs)
    listbox.select_row(rs[0])
    rs[1].set_state_flags(rs[1].get_state_flags() | Gtk.StateFlags.PRELIGHT, False)
    rs[2].set_state_flags(rs[2].get_state_flags() | Gtk.StateFlags.PRELIGHT, False)
    GLib.timeout_add(250, step2)
    return False

def step2():
    colors = sample()
    assert colors[1] == colors[2], f"hovered unselected rows differ: {colors}"
    assert colors[0] != colors[1], f"selected row is not highlighted: {colors}"
    lit = [i for i, c in enumerate(colors) if c != colors[1]]
    assert lit == [0], f"expected only row 0 highlighted, got {lit}: {colors}"
    # Pointer motion onto row 2 selects it; a stale event with the same coords does nothing.
    handler = getattr(rows()[2], "_on_row_pointer", None)
    rs = rows()
    rs[2].emit("motion-notify-event", _motion(700, 700))
    assert selected_index() == 2, selected_index()
    rs[1].emit("enter-notify-event", _crossing(700, 700))
    assert selected_index() == 2, "stale pointer event changed selection"
    print("LAUNCHER_HIGHLIGHT_OK")
    Gtk.main_quit()
    return False

def _motion(x, y):
    ev = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
    ev.x_root = x
    ev.y_root = y
    return ev

def _crossing(x, y):
    ev = Gdk.Event.new(Gdk.EventType.ENTER_NOTIFY)
    ev.x_root = x
    ev.y_root = y
    return ev

GLib.timeout_add(400, step1)
GLib.timeout_add(8000, Gtk.main_quit)
Gtk.main()
"""
        env = dict(os.environ)
        env.pop("DEMIARCH_NO_GTK", None)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", sys.executable, "-c", script, APP_LAUNCHER_PATH],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("LAUNCHER_HIGHLIGHT_OK", res.stdout)




class TestDaemonMode(unittest.TestCase):
    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_daemon_socket_latency_anchors_reloads_and_dismissal(self):
        script = r"""
import importlib.util
import json
import os
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time

app_launcher_path = sys.argv[1]
launcher_sh = sys.argv[2]
demiarch_menu_path = sys.argv[3]

spec = importlib.util.spec_from_file_location("app_launcher_mod", app_launcher_path)
mod = importlib.util.module_from_spec(spec)
sys.modules["app_launcher_mod"] = mod
spec.loader.exec_module(mod)

mspec = importlib.util.spec_from_file_location("demiarch_menu_mod", demiarch_menu_path)
menu_mod = importlib.util.module_from_spec(mspec)
sys.modules["demiarch_menu_mod"] = menu_mod
mspec.loader.exec_module(menu_mod)

with tempfile.TemporaryDirectory() as tmp:
    rt = os.path.join(tmp, "run")
    cfg = os.path.join(tmp, "config")
    waybar_dir = os.path.join(cfg, "waybar")
    apps_dir = os.path.join(tmp, "apps")
    os.makedirs(rt, mode=0o700)
    os.makedirs(waybar_dir)
    os.makedirs(apps_dir)

    colors_file = os.path.join(waybar_dir, "colors.css")
    with open(colors_file, "w", encoding="utf-8") as fh:
        fh.write("@define-color surface #111116;\n@define-color primary #aabbcc;\n")

    def write_desktop(filename, name):
        path = os.path.join(apps_dir, filename)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(
                "[Desktop Entry]\n"
                "Type=Application\n"
                f"Name={name}\n"
                "Exec=/bin/true\n"
                "Icon=application-x-executable\n"
            )
        return path

    write_desktop("alpha.desktop", "Alpha App")
    write_desktop("beta.desktop", "Beta App")

    env = dict(os.environ)
    env.pop("DEMIARCH_NO_GTK", None)
    env["XDG_RUNTIME_DIR"] = rt
    env["XDG_CONFIG_HOME"] = cfg
    env["DEMIARCH_APP_DIRS"] = apps_dir
    os.environ["XDG_RUNTIME_DIR"] = rt

    uid = os.getuid()
    sock_path = os.path.join(rt, f"demiarch-app-launcher.{uid}.sock")
    open_pidfile = os.path.join(rt, f"demiarch-app-launcher.{uid}.pid")
    daemon_pidfile = os.path.join(rt, f"demiarch-app-launcher-daemon.{uid}.pid")

    # 1. Create a stale socket file before starting the daemon; verify clean recovery.
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(sock_path)
    stale.close()
    assert os.path.exists(sock_path)

    # Start daemon directly so we can capture its stderr for GTK criticals check.
    daemon_proc = subprocess.Popen(
        [sys.executable, app_launcher_path, "--daemon"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                if mod.send_daemon_command("ping", sock_path=sock_path, timeout=0.2) == "pong":
                    break
            except OSError:
                time.sleep(0.05)
        assert mod.send_daemon_command("ping", sock_path=sock_path) == "pong"
        assert mod.send_daemon_command("status", sock_path=sock_path) == "closed"

        # 2. launcher.sh running must return non-zero while daemon is idle.
        r_idle = subprocess.run([launcher_sh, "running"], env=env, check=False)
        assert r_idle.returncode != 0, "launcher.sh running returned 0 while daemon idle"

        # 3. Warm open/close cycles via launcher.sh alternating center & southwest.
        open_times = []
        for i in range(8):
            anchor = "center" if i % 2 == 0 else "southwest"
            t0 = time.perf_counter()
            r = subprocess.run([launcher_sh, "--anchor", anchor], env=env, check=True)
            open_times.append((time.perf_counter() - t0) * 1000.0)
            assert subprocess.run([launcher_sh, "running"], env=env, check=False).returncode == 0
            info = json.loads(mod.send_daemon_command("info", sock_path=sock_path))
            assert info["open"] is True
            assert info["anchor"] == anchor
            if anchor == "center":
                assert (info["width"], info["height"]) == (mod.CENTER_WIDTH, mod.CENTER_HEIGHT)
            else:
                assert (info["width"], info["height"]) == (mod.CORNER_WIDTH, mod.CORNER_HEIGHT)

            # Toggle off via launcher.sh (repress)
            subprocess.run([launcher_sh], env=env, check=True)
            assert subprocess.run([launcher_sh, "running"], env=env, check=False).returncode != 0
            assert not os.path.exists(open_pidfile)

        # Baseline: the same shell script checks whether the launcher is running,
        # without opening it. Most of a warm open is this shared process overhead,
        # which grows when the machine is busy.
        baseline_times = []
        for _ in range(8):
            t0 = time.perf_counter()
            r_base = subprocess.run([launcher_sh, "running"], env=env, check=False)
            baseline_times.append((time.perf_counter() - t0) * 1000.0)
            assert r_base.returncode != 0

        # Bound the extra time needed to show the drawer while allowing for CPU load
        WARM_OPEN_OVERHEAD_BUDGET_MS = 25.0
        med_ms = statistics.median(open_times)
        baseline_ms = statistics.median(baseline_times)
        gap_ms = med_ms - baseline_ms
        latency = (
            f"warm open median {med_ms:.2f}ms, baseline median {baseline_ms:.2f}ms, "
            f"gap {gap_ms:.2f}ms (budget {WARM_OPEN_OVERHEAD_BUDGET_MS:.2f}ms)"
        )
        print(f"LAUNCHER_LATENCY {latency}", flush=True)
        assert gap_ms <= WARM_OPEN_OVERHEAD_BUDGET_MS, f"{latency}: {open_times}"

        # 4. launcher.sh dismiss hides an open launcher without stopping the daemon.
        subprocess.run([launcher_sh, "--anchor", "southwest"], env=env, check=True)
        assert subprocess.run([launcher_sh, "running"], env=env, check=False).returncode == 0
        subprocess.run([launcher_sh, "dismiss"], env=env, check=True)
        assert subprocess.run([launcher_sh, "running"], env=env, check=False).returncode != 0
        assert mod.send_daemon_command("ping", sock_path=sock_path) == "pong"

        # 5. Matugen colors.css reload on mtime change AND on SIGUSR2.
        info0 = json.loads(mod.send_daemon_command("info", sock_path=sock_path))
        assert info0["primary"] == "#aabbcc"
        with open(colors_file, "w", encoding="utf-8") as fh:
            fh.write("@define-color surface #222229;\n@define-color primary #ddeeff;\n")
        st = os.stat(colors_file)
        os.utime(colors_file, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        subprocess.run([launcher_sh], env=env, check=True)
        info1 = json.loads(mod.send_daemon_command("info", sock_path=sock_path))
        assert info1["primary"] == "#ddeeff", f"mtime color reload failed: {info1}"
        assert info1["surface"] == "#222229", f"mtime surface reload failed: {info1}"
        subprocess.run([launcher_sh], env=env, check=True)

        # SIGUSR2 reload while hidden
        with open(colors_file, "w", encoding="utf-8") as fh:
            fh.write("@define-color surface #101014;\n@define-color primary #123456;\n")
        os.kill(daemon_proc.pid, signal.SIGUSR2)
        deadline = time.monotonic() + 2.0
        reloaded = False
        while time.monotonic() < deadline:
            cur = json.loads(mod.send_daemon_command("info", sock_path=sock_path))
            if cur["primary"] == "#123456":
                reloaded = True
                break
            time.sleep(0.02)
        assert reloaded, "SIGUSR2 color reload failed"

        # 6. .desktop directory mtime reload (add & remove without restarting daemon).
        gamma_path = write_desktop("gamma.desktop", "Gamma Tool")
        st_dir = os.stat(apps_dir)
        os.utime(apps_dir, ns=(st_dir.st_atime_ns, st_dir.st_mtime_ns + 2_000_000_000))
        subprocess.run([launcher_sh], env=env, check=True)
        info_add = json.loads(mod.send_daemon_command("info", sock_path=sock_path))
        assert "Gamma Tool" in info_add["apps"], f"added app not loaded: {info_add['apps']}"
        subprocess.run([launcher_sh], env=env, check=True)

        os.remove(gamma_path)
        st_dir = os.stat(apps_dir)
        os.utime(apps_dir, ns=(st_dir.st_atime_ns, st_dir.st_mtime_ns + 4_000_000_000))
        subprocess.run([launcher_sh], env=env, check=True)
        info_rem = json.loads(mod.send_daemon_command("info", sock_path=sock_path))
        assert "Gamma Tool" not in info_rem["apps"], f"removed app still present: {info_rem['apps']}"
        subprocess.run([launcher_sh], env=env, check=True)

        # 7. Cross-menu dismissal: opening launcher dismisses an active demiarch_menu.
        menu_dir = os.path.join(rt, f"demiarch-menu-{uid}")
        os.makedirs(menu_dir, mode=0o700, exist_ok=True)
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            active_json = os.path.join(menu_dir, "active.json")
            with open(active_json, "w", encoding="utf-8") as fh:
                json.dump({"menu_id": "power", "pid": sleeper.pid}, fh)
            subprocess.run([launcher_sh], env=env, check=True)
            sleeper.wait(timeout=2.0)
            assert not os.path.exists(active_json)
        finally:
            if sleeper.poll() is None:
                sleeper.kill()
                sleeper.wait()

        # 8. demiarch_menu.close_app_launcher() dismisses the open drawer while keeping the daemon warm.
        assert os.path.exists(open_pidfile)
        assert menu_mod.close_app_launcher() is True
        assert not os.path.exists(open_pidfile)
        assert daemon_proc.poll() is None, "close_app_launcher killed the resident daemon"
        assert mod.send_daemon_command("ping", sock_path=sock_path) == "pong"
        assert mod.send_daemon_command("status", sock_path=sock_path) == "closed"
        # Calling close_app_launcher() while idle leaves the daemon alive and returns False.
        assert menu_mod.close_app_launcher() is False
        assert daemon_proc.poll() is None
        assert mod.send_daemon_command("ping", sock_path=sock_path) == "pong"
        # Cleanly stop daemon via SIGTERM and confirm full cleanup.
        daemon_proc.terminate()
        daemon_proc.wait(timeout=2.0)
        assert not os.path.exists(open_pidfile)
        assert not os.path.exists(daemon_pidfile)
        assert not os.path.exists(sock_path)
    finally:
        if daemon_proc.poll() is None:
            daemon_proc.terminate()
            try:
                daemon_proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                daemon_proc.kill()
                daemon_proc.wait()

    _, daemon_stderr = daemon_proc.communicate()
    assert "Gtk-CRITICAL" not in daemon_stderr, daemon_stderr
    assert "Gdk-CRITICAL" not in daemon_stderr, daemon_stderr

    # 9. Auto-spawn on first use when no daemon is running.
    assert not os.path.exists(sock_path)
    subprocess.run([launcher_sh, "--anchor", "southwest"], env=env, check=True)
    assert subprocess.run([launcher_sh, "running"], env=env, check=False).returncode == 0
    assert os.path.exists(sock_path)
    info_auto = json.loads(mod.send_daemon_command("info", sock_path=sock_path))
    assert info_auto["open"] is True and info_auto["anchor"] == "southwest"
    # Second press toggles closed while keeping daemon warm
    subprocess.run([launcher_sh], env=env, check=True)
    assert subprocess.run([launcher_sh, "running"], env=env, check=False).returncode != 0
    assert mod.send_daemon_command("ping", sock_path=sock_path) == "pong"
    # Cleanly quit auto-spawned daemon
    mod.send_daemon_command("quit", sock_path=sock_path)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and os.path.exists(sock_path):
        time.sleep(0.02)
    assert not os.path.exists(sock_path)

    print(f"DAEMON_TESTS_OK median_ms={med_ms:.2f} min_ms={min(open_times):.2f} max_ms={max(open_times):.2f}")
"""
        env = dict(os.environ)
        env.pop("DEMIARCH_NO_GTK", None)
        demiarch_menu_path = os.path.join(
            REPO_ROOT, "core", "desktops", "shared", "hypr", "demiarch_menu.py"
        )
        res = subprocess.run(
            [
                "xvfb-run",
                "-a",
                "-s",
                "-screen 0 1280x720x24",
                sys.executable,
                "-c",
                script,
                APP_LAUNCHER_PATH,
                LAUNCHER_SH_PATH,
                demiarch_menu_path,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("DAEMON_TESTS_OK", res.stdout)
        for line in res.stdout.splitlines():
            if line.startswith("LAUNCHER_LATENCY "):
                print(line)




class TestBarOutwardsAndPointerHover(unittest.TestCase):
    def test_card_background_matches_demiarch_menu(self):
        pal = mod.load_palette()
        css = mod.build_launcher_css(pal)
        self.assertIn(f"background-color: alpha({pal['surface']}, 0.88);", css)
        self.assertIn(f"background-color: {pal['container']};", css)
        self.assertIn(f"background-color: alpha({pal['primary']}, 0.22);", css)
        self.assertIn("background-image: none;", css)

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_southwest_bottom_up_sparse_alignment_and_wayland_hover(self):
        script = r"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("al", sys.argv[1])
m = importlib.util.module_from_spec(spec)
sys.modules["al"] = m
import gi; gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
spec.loader.exec_module(m)
from gi.repository import Gdk, GLib, Gtk

apps = [
    m.DesktopApp(f"a{i:02d}.desktop", name, f"cmd{i}", generic_name=desc)
    for i, (name, desc) in enumerate([
        ("Alpha Terminal", "First ranked"),
        ("Beta Browser", "Web"),
        ("Chromium", "Web"),
        ("Display", "Monitor"),
        ("Editor", "Text"),
        ("Files", "Manager"),
        ("Ghostty", "GPU terminal"),
        ("Htop", "Monitor"),
        ("Image Viewer", "Photos"),
        ("Kitty", "Terminal"),
    ])
]

def pump(ms=120):
    done = [False]
    GLib.timeout_add(ms, lambda: (done.__setitem__(0, True), False)[1])
    while not done[0]:
        Gtk.main_iteration_do(True)

win = m.create_launcher_window(anchor="southwest", apps=apps)
win.show_all()
pump(150)

# 1. Bottom-up ordering: #1 ranked app is at bottom closest to search box and selected by default.
rows = win.listbox.get_children()
assert len(rows) == len(apps)
assert rows[-1].app.name == "Alpha Terminal", rows[-1].app.name
assert rows[-2].app.name == "Beta Browser", rows[-2].app.name
assert win.listbox.get_selected_row() is rows[-1]

# 2. Scrolled to the bottom on open.
vadj = win.scrolled.get_vadjustment()
max_val = max(0.0, vadj.get_upper() - vadj.get_page_size())
assert abs(vadj.get_value() - max_val) <= 2.0, f"not scrolled to bottom: {vadj.get_value()} vs {max_val}"

# 3. Up arrow moves visually upward from #1 (bottom) to #2.
ev_up = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
ev_up.keyval = Gdk.KEY_Up
win._on_key_press(win, ev_up)
assert win.listbox.get_selected_row() is rows[-2]

# 4. Home returns to primary (#1 at bottom); End jumps to visual top.
ev_home = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
ev_home.keyval = Gdk.KEY_Home
win._on_key_press(win, ev_home)
assert win.listbox.get_selected_row() is rows[-1]
ev_end = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
ev_end.keyval = Gdk.KEY_End
win._on_key_press(win, ev_end)
assert win.listbox.get_selected_row() is rows[0]

# 5. Filtered sparse results (3 matches) hug the bottom right above search_box.
win.entry.set_text("Terminal")
pump(150)
sparse = win.listbox.get_children()
assert len(sparse) == 3, len(sparse)
assert sparse[-1].app.name == "Alpha Terminal"
assert win.listbox.get_selected_row() is sparse[-1]
_, row_y = sparse[-1].translate_coordinates(win, 0, 0)
_, search_y = win.search_box.translate_coordinates(win, 0, 0)
assert row_y + sparse[-1].get_allocation().height > search_y - 30, f"sparse rows floated at top: row_y={row_y}, search_y={search_y}"

# 6. Wayland-safe pointer hover: listbox motion with x_root=0, y_root=0 tracks cursor via local y.
target_row = sparse[0]
alloc = target_row.get_allocation()
ev_motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
ev_motion.x_root = 0.0
ev_motion.y_root = 0.0
ev_motion.x = 40.0
ev_motion.y = float(alloc.y + alloc.height // 2)
win._on_listbox_motion(win.listbox, ev_motion)
assert win.listbox.get_selected_row() is target_row, "listbox motion did not follow cursor"

# 7. EventBox inside each row receives pointer events with local coords even when root coords are 0,
# and a bubbled event from a child EventBox window must never snap _on_listbox_motion back to row 0.
ev_box = sparse[1].get_child()
assert isinstance(ev_box, Gtk.EventBox), type(ev_box)
ev_box_motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
ev_box_motion.x_root = 0.0
ev_box_motion.y_root = 0.0
ev_box_motion.x = 25.0
ev_box_motion.y = 12.0
win._on_row_pointer(ev_box, ev_box_motion, sparse[1])
assert win.listbox.get_selected_row() is sparse[1], "event_box motion did not follow cursor"

# Simulate bubbling from a child GdkWindow (not listbox.get_window()) with small child-local y.
class _FakeChildWinEvent:
    window = object()
    x = 25.0
    y = 5.0
    x_root = 0.0
    y_root = 0.0
win._on_listbox_motion(win.listbox, _FakeChildWinEvent())
assert win.listbox.get_selected_row() is sparse[1], "bubbled child event snapped selection back to row 0"

# Verify pure GTK3 CSS frame classes match demiarch_menu.py
fctx = win.frame.get_style_context()
assert fctx.has_class("launcher-frame") and fctx.has_class("southwest") and fctx.has_class("bottom-up")

# 8. Switching anchor to center reverses back to top-down order.
win.set_anchor("center")
win._populate("")
pump(100)
center_rows = win.listbox.get_children()
assert center_rows[0].app.name == "Alpha Terminal"
assert win.listbox.get_selected_row() is center_rows[0]
win.destroy()
print("BAR_OUTWARDS_HOVER_OK")
"""
        env = dict(os.environ)
        env.pop("DEMIARCH_NO_GTK", None)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", sys.executable, "-c", script, APP_LAUNCHER_PATH],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("BAR_OUTWARDS_HOVER_OK", res.stdout)



_FAKE_LAYER_SHELL = '''
class _E:
    TOP, BOTTOM, LEFT, RIGHT = "top", "bottom", "left", "right"


class _L:
    OVERLAY, TOP = "overlay", "top"


class _K:
    EXCLUSIVE, NONE, ON_DEMAND = "exclusive", "none", "on-demand"


class FakeLayerShell:
    """Records layer-shell calls per window; reports layer-shell as supported."""

    Edge, Layer, KeyboardMode = _E, _L, _K

    def __init__(self):
        self.calls = []  # [(window, call)]; windows are kept referenced so ids are not reused

    def is_supported(self):
        return True

    def __getattr__(self, name):
        def record(win, *args):
            self.calls.append((win, (name,) + args))
        return record

    def of(self, win, name):
        return [c[1:] for w, c in self.calls if w is win and c[0] == name]
'''


class TestFlushCornerPlacement(unittest.TestCase):
    """Corner anchors sit flush in the screen corner, over the bar (exclusive zone -1)."""

    def _run_probe(self, body):
        script = """
import importlib.util, sys
import gi; gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk
spec = importlib.util.spec_from_file_location('al', sys.argv[1])
m = importlib.util.module_from_spec(spec)
sys.modules['al'] = m
spec.loader.exec_module(m)
def pump():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
APPS = [m.DesktopApp('a.desktop', 'Ghostty', 'ghostty')]
ANCHORS = ('center', 'southwest', 'southeast', 'northwest', 'northeast', 'north', 'south', 'west', 'east')
""" + _FAKE_LAYER_SHELL + body
        env = dict(os.environ)
        env.pop("DEMIARCH_NO_GTK", None)
        return subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", sys.executable, "-c", script, APP_LAUNCHER_PATH],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_every_anchor_uses_overlay_layer_and_exclusive_zone_minus_one(self):
        res = self._run_probe("""
fake = FakeLayerShell()
m._import_layer_shell = lambda: fake
for anchor in ANCHORS:
    win = m.create_launcher_window(anchor=anchor, apps=APPS)
    win.show_all()
    pump()
    if anchor == 'center':
        assert fake.of(win, 'set_layer') == [('overlay',)], (anchor, fake.of(win, 'set_layer'))
        assert fake.of(win, 'set_exclusive_zone') == [(-1,)], (anchor, fake.of(win, 'set_exclusive_zone'))
    else:
        assert fake.of(win, 'set_layer') == [], (anchor, fake.of(win, 'set_layer'))
        assert win._placer is not None, anchor
        assert win._placer.window is win and win._placer.anchor == anchor, anchor
        assert win._panel_class == 'org.demiarch.panel.' + anchor, (anchor, win._panel_class)
    margins = fake.of(win, 'set_margin')
    assert all(v == 0 for _edge, v in margins), (anchor, margins)
    win.dismiss()
print('LAYER_FLUSH_OK')
""")
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("LAYER_FLUSH_OK", res.stdout)

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_x11_fallback_corner_anchors_are_flush_with_screen_edges(self):
        res = self._run_probe("""
display = Gdk.Display.get_default()
mon = display.get_primary_monitor() or display.get_monitor(0)
g = mon.get_geometry()
for anchor in ANCHORS:
    win = m.create_launcher_window(anchor=anchor, apps=APPS)
    win.show_all()
    pump()
    (x, y), (w, h) = win.get_position(), win.get_size()
    if 'west' in anchor:
        assert x == g.x, (anchor, x)
    elif 'east' in anchor:
        assert x == g.x + g.width - w, (anchor, x, w)
    if 'south' in anchor:
        assert y == g.y + g.height - h, (anchor, y, h, g.height)
    elif 'north' in anchor:
        assert y == g.y, (anchor, y)
    win.dismiss()
print('X11_FLUSH_OK')
""")
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("X11_FLUSH_OK", res.stdout)

    def test_backdrop_stays_on_top_layer_with_exclusive_zone_minus_one(self):
        with open(os.path.join(HYPR_DIR, "demiarch_gtk.py"), encoding="utf-8") as fh:
            src = fh.read()
        backdrop = src[src.index("class _PanelBackdrop:"):]
        backdrop = backdrop[: backdrop.index("\nclass ", 1)]
        self.assertIn("LayerShell.set_layer(window, LayerShell.Layer.TOP)", backdrop)
        self.assertIn("LayerShell.set_exclusive_zone(window, -1)", backdrop)

class TestDaemonAnchoredSurfaceSwap(unittest.TestCase):
    """A daemon pre-warmed centred (layer surface) must open --anchor southwest as a floating panel."""

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_daemon_started_without_anchor_opens_southwest_as_floating_panel(self):
        script = r"""
import importlib.util, json, os, subprocess, sys, tempfile, time
path = sys.argv[1]
base = tempfile.mkdtemp(prefix="launcher-swap-")
rt = os.path.join(base, "rt"); os.makedirs(rt, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = rt
os.environ["XDG_CONFIG_HOME"] = os.path.join(base, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(base, "cache")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
os.environ.pop("DEMIARCH_NO_GTK", None)
spec = importlib.util.spec_from_file_location("app_launcher_swap", path)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib, Gdk

def pump(ms=300):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

import re
def classes():
    out = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True).stdout
    ids = re.findall(r"(0x[0-9a-f]+)", out)
    res = []
    for wid in ids:
        c = subprocess.run(["xprop", "-id", wid, "WM_CLASS"], capture_output=True, text=True).stdout
        if "WM_CLASS" in c and "=" in c:
            res.append(c.strip())
    return res

proc = subprocess.Popen([sys.executable, path, "--daemon"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
try:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            if m.send_daemon_command("ping", timeout=0.2) == "pong":
                break
        except OSError:
            time.sleep(0.05)
    assert m.send_daemon_command("status") == "closed"
    # Same entry point as the bar's Apps button: launcher.sh --anchor southwest.
    launcher_sh = os.path.join(os.path.dirname(os.path.realpath(path)), "launcher.sh")
    subprocess.run([launcher_sh, "--anchor", "southwest"], capture_output=True, text=True, timeout=10)
    time.sleep(0.6)
    info = json.loads(m.send_daemon_command("info"))
    assert info["open"] and info["anchor"] == "southwest", info
    # Under Xvfb there is no gtk-layer-shell, so the X11 WM_CLASS stays the program class
    # "org.demiarch.launcher" (set at startup, before the window was realized). On Hyprland
    # the floating rule matches org.demiarch.panel.<anchor>, which the daemon sets on the
    # fresh window it builds for an anchored open (checked by the layer-shell case below).
    tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True).stdout
    placed = []
    for line in tree.splitlines():
        mm = re.search(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)\s+\+(-?\d+)\+(-?\d+)", line)
        if mm and mm.group(1) == "480" and mm.group(2) == "520":
            placed.append((int(mm.group(5)), int(mm.group(6))))
    screen = Gdk.Screen.get_default()
    sh = screen.get_height()
    assert placed, tree
    assert any(x <= 16 and abs((y + 520) - (sh - 44 - 8)) <= 16 or (x <= 16 and y + 520 >= sh - 80) for x, y in placed), (placed, sh, tree)
    assert m.send_daemon_command("ping") == "pong"
    assert m.send_daemon_command("dismiss") == "closed"
    assert m.send_daemon_command("open center") == "opened"
    assert json.loads(m.send_daemon_command("info"))["anchor"] == "center"
    assert m.send_daemon_command("ping") == "pong"
    assert proc.poll() is None, "daemon exited"
finally:
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()

# Layer-shell path (Hyprland): a centred window realized as a layer surface is replaced
# by a fresh floating window for an anchored open, and the daemon loop keeps running.
class FakeLayer:
    Layer = type("L", (), {"OVERLAY": 1})
    KeyboardMode = type("K", (), {"EXCLUSIVE": 1})
    Edge = type("E", (), {"TOP": 0, "BOTTOM": 1, "LEFT": 2, "RIGHT": 3})
    calls = []
    @staticmethod
    def is_supported():
        return True
    @staticmethod
    def init_for_window(w):
        FakeLayer.calls.append("init")
    def __getattr__(self, name):
        return lambda *a, **k: None
real_import = m._import_layer_shell
fake = FakeLayer()
m._import_layer_shell = lambda: fake
d = m.LauncherDaemon.__new__(m.LauncherDaemon)
d._icon_cache = {}
w = m.create_launcher_window(anchor="center", apps=[], daemon_mode=True)
w._layer_shell_initialized = True
w._surface_rebuilder = d._rebuild_window_for_anchor
d.window = w
state = {}
def step():
    w.present_at("southwest")
    state["swapped"] = d.window is not w
    state["layer"] = bool(getattr(d.window, "_layer_shell_initialized", False))
    state["class"] = getattr(d.window, "_panel_class", None)
    state["anchor"] = d.window.anchor
    state["open"] = d.window.is_open
    d.window.present_at("center")
    state["back_to_center_swapped"] = d.window is not w and d.window.anchor == "center"
    state["level"] = Gtk.main_level()
    Gtk.main_quit()
    return False
GLib.idle_add(step)
Gtk.main()
m._import_layer_shell = real_import
assert state["swapped"], state
assert not state["layer"], state
assert state["class"] == "org.demiarch.panel.southwest", state
assert state["anchor"] == "southwest" and state["open"], state
assert state["level"] > 0, state
print("SWAP_OK", state, flush=True)
"""
        res = subprocess.run(
            ["xvfb-run", "-a", sys.executable, "-c", script, APP_LAUNCHER_PATH],
            capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("SWAP_OK", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
