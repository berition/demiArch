#!/usr/bin/env python3
"""Screensaver slideshow (#599): settings, rotation pictures, rendering and dismissal.

Uses a temporary HOME, a pseudo-terminal and mocked desktop commands. No Hyprland needed.
  xvfb-run -a python3 core/tests/test-screensaver-slideshow-599.py
"""
import base64
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from unittest import mock
import zlib

sys.dont_write_bytecode = True
HERE = Path(os.path.realpath(__file__)).parent
CORE = HERE.parent
HYPR = CORE / "desktops/shared/hypr"
SS = HYPR / "screensaver.sh"
WP = HYPR / "wallpaper.sh"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def png(path, color=(255, 0, 0), width=8, height=4):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"".join(b"\0" + bytes(color) * width for _ in range(height))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b""))
    return path


def frames(data):
    result = []
    active = None
    payload = bytearray()
    for match in re.finditer(rb"\x1b_G([^;\x1b]*)(?:;([^\x1b]*))?\x1b\\", data):
        control = dict(part.split("=", 1) for part in match.group(1).decode().split(","))
        if control.get("a") == "T":
            active = control
            payload = bytearray()
        if active is not None:
            payload.extend(match.group(2) or b"")
            if control.get("m") == "0":
                result.append((active, zlib.decompress(base64.b64decode(payload))))
                active = None
    return result


def center(frame):
    control, raw = frame
    width, height = int(control["s"]), int(control["v"])
    offset = ((height // 2) * width + width // 2) * 3
    return tuple(raw[offset:offset + 3])


def nearest(pixel):
    # Overlay can shift color values by one or two levels.
    return tuple(255 if value > 127 else 0 for value in pixel)


def alive(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


class SlideshowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="screensaver-599-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.mock = self.root / "mock"
        for directory in (self.home / ".config/hypr", self.bin, self.mock, self.root / "run"):
            directory.mkdir(parents=True)
        for name in ("screensaver.txt", "screensaver-small.txt"):
            (self.home / ".config/hypr" / name).symlink_to(HYPR / name)
        self.lib = self.home / "Pictures/Wallpapers"
        self.lib.mkdir(parents=True)
        self.state = self.home / ".local/state/demiarch"
        self.config = self.home / ".config/demiarch/screensaver.conf"
        self.env = dict(os.environ)
        for key in ("WALLPAPER_DIR", "XDG_PICTURES_DIR"):
            self.env.pop(key, None)
        self.env.update(
            HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"),
            XDG_STATE_HOME=str(self.home / ".local/state"),
            XDG_CACHE_HOME=str(self.home / ".cache"),
            XDG_RUNTIME_DIR=str(self.root / "run"),
            PATH=f"{self.bin}:{os.environ['PATH']}",
            MOCK=str(self.mock), PYTHONDONTWRITEBYTECODE="1",
            NO_AT_BRIDGE="1",
        )
        self.command("hyprctl", r"""#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
case "$*" in
  "monitors -j") printf '[{"name":"DP-1","focused":true}]' ;;
  "activewindow -j")
    if [[ -e $MOCK/unfocused ]]; then printf '{"class":"other"}';
    else printf '{"class":"org.demiarch.screensaver"}'; fi ;;
  "clients -j") printf '[]' ;;
  "layers -j") printf '{}' ;;
  cursorpos) cat "$MOCK/cursor" 2>/dev/null || printf '100, 100' ;;
esac
""")
        self.command("pgrep", """#!/usr/bin/env bash
[[ " $* " == *" -x tte "* ]] && exit 0
exit 1
""")
        self.command("pkill", '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$MOCK/pkill"\nexit 0\n')
        self.command("tte", '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$MOCK/tte"\nsleep 0.05\n')
        self.command("ghostty", '#!/usr/bin/env bash\nexit 0\n')
        for name in ("matugen", "swaybg", "mpvpaper", "notify-send", "hypridle"):
            self.command(name, f'#!/usr/bin/env bash\nprintf "%s\\n" "{name} $*" >> "$MOCK/side-effects"\nexit 0\n')
        (self.mock / "cursor").write_text("100, 100")

    def command(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)

    def run_script(self, script, *args, check=True):
        result = subprocess.run(["bash", str(script), *args], env=self.env,
                                capture_output=True, timeout=15)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return result

    def ss(self, *args, check=True):
        return self.run_script(SS, *args, check=check).stdout.decode().strip()

    def listing(self):
        data = self.run_script(WP, "rotation-images").stdout
        return [os.fsdecode(p) for p in data.split(b"\0") if p]

    def wallpaper_mode(self, mode):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "wallpaper-mode").write_text(mode + "\n")

    def test_default_and_legacy_settings(self):
        self.assertEqual(self.ss("get", "mode"), "logo")
        self.assertIn("mode: logo", self.ss("status").splitlines())
        self.assertFalse(self.config.exists())
        self.assertEqual(self.ss("mode"), "logo")
        self.config.parent.mkdir(parents=True)
        legacy = "enabled=off\ntimeout=120\neffects=matrix\nart=logo\nscreen-off=60\nlock=on\nmouse-dismiss=off\n"
        self.config.write_text(legacy)
        self.assertEqual(self.ss("get", "mode"), "logo")
        self.assertEqual(self.config.read_text(), legacy)
        self.ss("mode", "slideshow")
        self.assertEqual(self.ss("get", "mode"), "slideshow")
        self.ss("mode", "logo")
        for line in legacy.splitlines():
            self.assertIn(line, self.config.read_text().splitlines())

    def test_cli_persistence_invalid_values_and_reset(self):
        self.ss("mode", "slideshow")
        self.assertIn("mode=slideshow", self.config.read_text().splitlines())
        self.ss("effects", "rain")
        self.assertEqual(self.ss("get", "mode"), "slideshow")
        self.assertIn("mode: slideshow", self.ss("status").splitlines())
        dump = subprocess.run([sys.executable, str(HYPR / "screensaver-settings.py"), "--dump"],
                              env=self.env, capture_output=True, text=True, timeout=15, check=True)
        self.assertEqual(json.loads(dump.stdout)["mode"], "slideshow")
        before = self.config.read_bytes()
        self.assertNotEqual(self.run_script(SS, "mode", "invalid", check=False).returncode, 0)
        self.assertEqual(self.config.read_bytes(), before)
        self.config.write_text(self.config.read_text().replace("mode=slideshow", "mode=invalid"))
        self.assertEqual(self.ss("get", "mode"), "logo")
        self.ss("mode", "slideshow")
        self.ss("reset")
        self.assertEqual(self.ss("get", "mode"), "logo")
        self.assertFalse((self.mock / "side-effects").exists())

    def test_rotation_list_follows_wallpaper_modes(self):
        disabled = png(self.lib / "disabled.png")
        first = png(self.lib / "enabled/a space.png")
        sub = png(self.lib / "sub/line\nbreak.PNG")
        (self.lib / "enabled/sub.png").symlink_to(sub)
        (self.lib / "enabled/duplicate.png").symlink_to(sub)
        (self.lib / "enabled/broken.png").symlink_to(self.lib / "missing.png")
        (self.lib / "enabled/notes.txt").write_text("not an image")
        for ext in ("mp4", "MOV", "webm", "mkv"):
            (self.lib / "enabled" / f"video.{ext}").write_bytes(b"video")
        video = self.lib / "enabled/video.mp4"
        (self.lib / "enabled/disguised.png").symlink_to(video)

        self.assertEqual(set(self.listing()), {str(first), str(sub)})
        self.assertEqual(len(self.listing()), 2)
        self.wallpaper_mode("on")
        self.assertEqual(set(self.listing()), {str(disabled), str(first), str(sub)})
        self.wallpaper_mode("off")
        self.assertEqual(self.listing(), [])
        self.wallpaper_mode("custom")
        shutil.rmtree(self.lib / "enabled")
        self.assertEqual(self.listing(), [])

        custom = self.root / "custom library"
        image = png(custom / "enabled/custom.png")
        self.env["WALLPAPER_DIR"] = str(custom)
        self.assertEqual(self.listing(), [str(image)])

    def test_listing_is_read_only_and_supports_legacy_folder(self):
        self.lib.rmdir()
        legacy = self.home / "Pictures/wallpapers"
        image = png(legacy / "enabled/old.png")
        self.assertEqual(self.listing(), [str(image)])
        self.assertTrue(image.exists())
        self.assertFalse(self.lib.exists())
        self.assertFalse(self.state.exists())
        self.assertFalse((self.home / ".cache").exists())

    def renderer(self):
        return load_module("screensaver_slideshow", HYPR / "screensaver-slideshow.py")

    def test_cycling_skips_corrupt_images_and_tracks_rotation(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg is missing")
        red = png(self.lib / "enabled/a.png", (255, 0, 0))
        (self.lib / "enabled/b.png").write_bytes(b"corrupt")
        blue = png(self.lib / "enabled/c.png", (0, 0, 255))
        module = self.renderer()
        size = (10, 40, 80, 80)
        slides = module.Slideshow(str(WP))

        def show():
            frame = slides.next(size)
            self.assertIsNotNone(frame)
            width, height, data = frame
            raw = zlib.decompress(data)
            offset = ((height // 2) * width + width // 2) * 3
            self.assertEqual(raw[:3], b"\0\0\0")  # letterbox
            return bytes(nearest(raw[offset:offset + 3]))

        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual([show() for _ in range(5)],
                             [b"\xff\0\0", b"\0\0\xff", b"\xff\0\0", b"\0\0\xff", b"\xff\0\0"])
            blue.unlink()
            self.assertEqual(show(), b"\xff\0\0")
            red.unlink()
            self.assertIsNone(slides.next(size))

    def start_run(self):
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 10, 20, 200, 100))
        proc = subprocess.Popen(["bash", str(SS), "run"], stdin=slave, stdout=slave,
                                stderr=slave, env=self.env, start_new_session=True)
        os.close(slave)
        output = bytearray()
        stopped = threading.Event()

        def reader():
            import select
            while not stopped.is_set():
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        break
                    if not data:
                        break
                    output.extend(data)

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()

        def cleanup():
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stopped.set()
            thread.join(timeout=2)
            os.close(master)

        self.addCleanup(cleanup)
        return proc, master, output

    def wait_for(self, predicate, output, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        self.fail("timed out; terminal output: " + repr(bytes(output[-1500:])))

    def snapshot(self):
        result = {}
        for directory in (self.lib, self.state, self.home / ".cache"):
            if directory.exists():
                for path in sorted(directory.rglob("*")):
                    result[str(path)] = path.read_bytes() if path.is_file() else None
        return result

    def test_running_slideshow_is_display_only_and_key_ends_it(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg is missing")
        image = png(self.lib / "enabled/a.png", (255, 0, 0))
        self.state.mkdir(parents=True)
        (self.state / "wallpaper-current").write_text(str(image) + "\n")
        (self.state / "wallpapers-test.queue").write_text(str(image) + "\n")
        # Shorten only the interval; use the real renderer and decoder.
        real_python = sys.executable
        self.command("python3", f"""#!{real_python}
import importlib.util, os, sys
if len(sys.argv) == 3 and sys.argv[1].endswith("screensaver-slideshow.py"):
    spec = importlib.util.spec_from_file_location("slides", sys.argv[1])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = module.play
    module.play = lambda wallpaper: original(wallpaper, interval=0.5)
    sys.exit(module.main(sys.argv[1:]))
os.execv({real_python!r}, [{real_python!r}] + sys.argv[1:])
""")
        png(self.lib / "enabled/b.png", (0, 0, 255))
        self.ss("mode", "slideshow")
        before = self.snapshot()
        proc, master, output = self.start_run()
        self.wait_for(lambda: len(frames(bytes(output))) >= 3, output)
        shown = frames(bytes(output))
        self.assertEqual([nearest(center(f)) for f in shown[:3]],
                         [(255, 0, 0), (0, 0, 255), (255, 0, 0)])
        self.assertEqual(shown[0][0]["c"], "20")
        self.assertEqual(shown[0][0]["r"], "10")
        children = subprocess.run(["/usr/bin/ps", "-o", "pid=,args=", "--ppid", str(proc.pid)],
                                  capture_output=True, text=True, timeout=5).stdout.splitlines()
        renderer_pids = [int(line.split(None, 1)[0]) for line in children
                         if "screensaver-slideshow.py" in line]
        self.assertEqual(len(renderer_pids), 1, children)

        # Resizing redraws the current picture at the new terminal size.
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 8, 16, 160, 80))
        self.wait_for(lambda: any(f[0]["s"] == "160" for f in frames(bytes(output))), output)

        os.write(master, b"x")
        self.assertEqual(proc.wait(timeout=5), 0)
        self.assertFalse(alive(renderer_pids[0]))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.mock / "side-effects").exists())
        self.assertFalse((self.mock / "tte").exists())
        self.assertIn("invisible = false", (self.mock / "hyprctl").read_text())

    def test_focus_mouse_and_signal_end_slideshow(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg is missing")
        png(self.lib / "enabled/a.png")
        self.ss("mode", "slideshow")
        for action in ("focus", "mouse", "signal"):
            with self.subTest(action=action):
                (self.mock / "unfocused").unlink(missing_ok=True)
                (self.mock / "cursor").write_text("100, 100")
                proc, _, output = self.start_run()
                self.wait_for(lambda: bool(frames(bytes(output))), output)
                if action == "mouse":
                    # Movement during the first second is ignored by the screensaver.
                    time.sleep(1.2)
                if action == "focus":
                    (self.mock / "unfocused").touch()
                elif action == "mouse":
                    (self.mock / "cursor").write_text("300, 300")
                else:
                    proc.send_signal(signal.SIGTERM)
                self.assertEqual(proc.wait(timeout=5), 0)
        self.assertFalse((self.mock / "tte").exists())

    def test_empty_rotation_falls_back_to_logo(self):
        png(self.lib / "disabled.png")
        (self.lib / "enabled").mkdir()
        (self.lib / "enabled/video.mp4").write_bytes(b"video")
        self.ss("mode", "slideshow")
        proc, master, output = self.start_run()
        self.wait_for(lambda: (self.mock / "tte").exists(), output)
        os.write(master, b"x")
        self.assertEqual(proc.wait(timeout=8), 0)
        self.assertTrue((self.mock / "tte").exists())
        self.assertEqual(frames(bytes(output)), [])

    def test_preview_uses_existing_screensaver_windows(self):
        self.ss("mode", "slideshow")
        self.ss("disable")
        self.ss("preview")
        log = (self.mock / "hyprctl").read_text()
        self.assertIn("--class=org.demiarch.screensaver", log)
        self.assertIn("--window-decoration=none", log)
        links = (CORE / "packages/screensaver.conf").read_text()
        self.assertIn(
            "desktops/shared/hypr/screensaver-slideshow.py:~/.config/hypr/screensaver-slideshow.py",
            links)

    def test_settings_window(self):
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            self.skipTest("no display")
        result = subprocess.run([sys.executable, __file__, "--gui"], env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def gui():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    sys.path.insert(0, str(HYPR))
    import demiarch_gtk as dg
    dg.init()
    settings = load_module("screensaver_settings", HYPR / "screensaver-settings.py")
    app = settings.ScreensaverSettings(dg, Gtk)
    try:
        assert app.mode.get_active_id() == "logo"
        app.mode.set_active_id("slideshow")
        assert settings.read_settings()["mode"] == "slideshow"
        assert app.mode.get_active_id() == "slideshow"
        app.on_reset()
        assert app.mode.get_active_id() == "logo"
        assert settings.read_settings()["mode"] == "logo"
    finally:
        app.win.destroy()


if __name__ == "__main__":
    if sys.argv[1:] == ["--gui"]:
        gui()
    else:
        unittest.main(verbosity=2)
