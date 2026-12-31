#!/usr/bin/env python3
"""Themed new-tab page: template, served files, handler, migration and on/off setting."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
CORE = Path(__file__).resolve().parents[1]
SRC = CORE / "packages/browser/newtab"
LEGACY = ["matugen-gradient.path", "matugen-gradient.service", "matugen-gradient-server.service"]

SYSTEMCTL = r'''#!/usr/bin/env python3
import json, os, sys
base = os.environ["TEST_BASE"]
args = sys.argv[1:]
with open(os.path.join(base, "calls"), "a") as f:
    policy = os.path.exists(os.path.join(base, "root/etc/brave/policies/recommended/demiarch-newtab.json"))
    f.write("systemctl " + " ".join(args) + " | policy=" + ("yes" if policy else "no") + chr(10))
path = os.path.join(base, "systemd.json")
data = json.load(open(path)) if os.path.exists(path) else {"enabled": [], "active": []}
a = [x for x in args if x != "--user"]
cmd = a[0] if a else ""
units = [x for x in a[1:] if not x.startswith("-")]
rc = 0
if os.environ.get("TEST_OFFLINE"):
    sys.exit(1)
if cmd == os.environ.get("TEST_FAIL_SYSTEMCTL"):
    sys.exit(1)
if cmd in ("enable", "disable"):
    for u in units:
        data["enabled"] = [x for x in data["enabled"] if x != u]
        if cmd == "enable":
            data["enabled"].append(u)
        if "--now" in a:
            data["active"] = [x for x in data["active"] if x != u]
            if cmd == "enable":
                data["active"].append(u)
elif cmd == "stop":
    data["active"] = [x for x in data["active"] if x not in units]
elif cmd == "is-enabled":
    on = units[0] in data["enabled"]
    print("enabled" if on else "disabled")
    rc = 0 if on else 1
elif cmd == "is-active":
    on = units[0] in data["active"]
    if "--quiet" not in a:
        print("active" if on else "inactive")
    rc = 0 if on else 3
json.dump(data, open(path, "w"))
sys.exit(rc)
'''

SUDO = r'''#!/usr/bin/env python3
import os, sys
base = os.environ["TEST_BASE"]
with open(os.path.join(base, "calls"), "a") as f:
    f.write("sudo " + " ".join(sys.argv[1:]) + chr(10))
if os.environ.get("TEST_DENY_SUDO"):
    print("sudo: authentication cancelled", file=sys.stderr)
    sys.exit(1)
a = sys.argv[1:]
if "--" in a:
    a = a[a.index("--") + 1:]
elif a and a[0].startswith("-"):
    sys.exit(2)
os.execvp(a[0], a)
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.root = self.base / "root"
        self.bin = self.base / "bin"
        for d in (self.home, self.root, self.bin):
            d.mkdir()
        (self.root / 'etc').mkdir()
        self.stub(self.bin / "systemctl", SYSTEMCTL)
        self.stub(self.bin / "sudo", SUDO)
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "USER": subprocess.check_output(["id", "-un"], text=True).strip(),
            "TEST_BASE": str(self.base),
            "DEMIARCH_ROOT": str(CORE),
            "DEMIARCH_DESTDIR": str(self.root),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
        }
        self.env["DEMIARCH_USER"] = self.env["USER"]
        self.serve = self.home / ".local/share/demiarch/newtab"
        self.units = self.home / ".config/systemd/user"
        self.marker = self.home / ".local/state/demiarch/newtab-migrated"
        self.policy = self.root / "etc/brave/policies/recommended/demiarch-newtab.json"

    def stub(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def install(self, ok=True, **extra):
        script = f'''set -euo pipefail
source "{CORE}/lib/common.sh"
source "{CORE}/lib/packages.sh"
browser_newtab_setup
'''
        return self.run_cmd(["bash", "-c", script], ok=ok, **extra)

    def run_cmd(self, args, ok=True, **extra):
        env = dict(self.env, **extra)
        r = subprocess.run(args, env=env, text=True, capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def ctl(self, *args, ok=True, **extra):
        return self.run_cmd(["python3", str(SRC / "newtab.py"), *args], ok=ok, **extra)

    def calls(self):
        p = self.base / "calls"
        return p.read_text().splitlines() if p.exists() else []

    def clear(self):
        (self.base / "calls").write_text("")

    def systemd(self):
        p = self.base / "systemd.json"
        return json.loads(p.read_text()) if p.exists() else {"enabled": [], "active": []}

    def snapshot(self):
        result = {}
        for top in (self.home, self.root):
            for p in sorted(top.rglob("*")):
                key = str(p.relative_to(self.base))
                if p.is_symlink():
                    result[key] = ("link", os.readlink(p))
                elif p.is_file():
                    result[key] = ("file", p.read_bytes())
                else:
                    result[key] = ("dir",)
        return result

    def legacy(self, custom=False):
        self.units.mkdir(parents=True, exist_ok=True)
        wants = self.units / "default.target.wants"
        wants.mkdir(exist_ok=True)
        for u in LEGACY:
            (self.units / u).write_text("[Unit]\n")
            (wants / u).symlink_to(self.units / u)
        old = self.home / ".local/share/matugen-gradient"
        old.mkdir(parents=True)
        content = (SRC / "index.html").read_bytes()
        if custom:
            content += b"<!-- customized -->\n"
        (old / "index.html").write_bytes(content)
        (self.base / "systemd.json").write_text(json.dumps({"enabled": LEGACY, "active": LEGACY}))
        self.stub(self.home / ".config/hypr/wallpaper.sh", f'''#!/usr/bin/env bash
echo "theme $1" >> "{self.base}/calls"
printf ':root {{ --gradient-start: #111111; --gradient-end: #222222; }}\n' > "{self.serve}/gradient.css"
''')
        default = self.home / ".config/hypr/wallpapers/demiarch-default.jpg"
        default.parent.mkdir(parents=True, exist_ok=True)
        default.write_bytes(b"image")
        return old


class TemplateTests(unittest.TestCase):
    def test_template_registered_and_renders(self):
        shared = CORE / "desktops/shared/matugen"
        with open(shared / "config.toml", "rb") as f:
            t = tomllib.load(f)["templates"]["newtab"]
        self.assertEqual(t["output_path"], "~/.local/share/demiarch/newtab/gradient.css")
        self.assertNotIn("post_hook", t)
        links = (CORE / "packages/matugen.conf").read_text()
        self.assertIn(
            "desktops/shared/matugen/templates/newtab.css:~/.config/matugen/templates/newtab.css",
            links)
        template = shared / t["input_path"]
        matugen = os.environ.get("MATUGEN") or shutil.which("matugen")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "gradient.css"
            if matugen:
                cfg = Path(tmp) / "config.toml"
                cfg.write_text(chr(10).join([
                    "[config]", "[templates.newtab]",
                    f"input_path = '{template}'", f"output_path = '{out}'"]) + chr(10))
                env = dict(os.environ, HOME=tmp)
                subprocess.run([matugen, "-q", "-c", str(cfg), "color", "hex", "#336699"],
                               check=True, env=env, stdout=subprocess.DEVNULL)
                data = json.loads(subprocess.check_output(
                    [matugen, "-q", "-c", str(cfg), "--dry-run", "-j", "hex", "color", "hex", "#336699"],
                    env=env))
                css = out.read_text()
                colors = data["colors"]
                start = colors["surface_container_lowest"]
                end = colors["surface_container_highest"]
                def value(v):
                    if isinstance(v, dict):
                        return value(v.get("default") or v.get("dark") or v["color"])
                    return v.lower()
                self.assertIn("--gradient-start: " + value(start) + ";", css)
                self.assertIn("--gradient-end: " + value(end) + ";", css)
            else:
                css = template.read_text()
                self.assertIn("--gradient-start: {{colors.surface_container_lowest.default.hex}};", css)
                self.assertIn("--gradient-end: {{colors.surface_container_highest.default.hex}};", css)

    def test_units_use_loopback_socket_activation(self):
        sock = (SRC / "demiarch-newtab.socket").read_text().splitlines()
        self.assertEqual([l for l in sock if l.startswith("Listen")], ["ListenStream=127.0.0.1:8741"])
        self.assertIn("WantedBy=sockets.target", sock)
        service = (SRC / "demiarch-newtab.service").read_text().splitlines()
        for line in ("Requires=demiarch-newtab.socket", "ProtectSystem=strict", "PrivateTmp=yes",
                     "NoNewPrivileges=yes", "ReadOnlyPaths=%h/.local/share/demiarch/newtab"):
            self.assertIn(line, service)


class SetupTests(Base):
    def test_fresh_install_is_on_and_serves_only_two_files(self):
        self.install()
        self.assertEqual(sorted(p.name for p in self.serve.iterdir()), ["gradient.css", "index.html"])
        self.assertEqual(os.readlink(self.serve / "index.html"),
                         str(self.root / "usr/share/demiarch/newtab/index.html"))
        page = (self.serve / "index.html").read_text()
        self.assertIn("<title>New Tab</title>", page)
        self.assertIn('href="gradient.css"', page)
        self.assertIn("linear-gradient(45deg", page)
        css = (self.serve / "gradient.css").read_text()
        self.assertIn("--gradient-start: #140c0b;", css)
        self.assertIn("--gradient-end: #3d3230;", css)
        self.assertEqual(json.loads(self.policy.read_text()), {
            "HomepageLocation": "http://127.0.0.1:8741/", "HomepageIsNewTabPage": False})
        self.assertIn("demiarch-newtab.socket", self.systemd()["active"])

        (self.serve / "gradient.css").write_text("generated")
        self.clear()
        self.install()
        self.ctl("migrate")
        self.assertEqual((self.serve / "gradient.css").read_text(), "generated")
        # A clean install is already set up, so later migrations do nothing.
        self.assertEqual(self.calls(), [])

    def test_clean_existing_install_migration_only_enables(self):
        self.install(TEST_OFFLINE="1")
        self.marker.unlink()
        (self.units / "sockets.target.wants/demiarch-newtab.socket").unlink()
        self.clear()
        self.ctl("migrate")
        calls = self.calls()
        self.assertIn("systemctl --user enable --now demiarch-newtab.socket | policy=yes", calls)
        self.assertFalse(any("matugen-gradient" in c or " disable " in c for c in calls))

    def test_offline_install_writes_enablement_link(self):
        self.install(TEST_OFFLINE="1")
        link = self.units / "sockets.target.wants/demiarch-newtab.socket"
        self.assertEqual(os.readlink(link), str(self.root / "usr/lib/systemd/user/demiarch-newtab.socket"))
        self.assertTrue(self.policy.exists())

    def test_migration_replaces_old_units_once(self):
        old = self.legacy(custom=True)
        self.install(DEMIARCH_NEWTAB_DEFERRED="1")
        self.assertFalse(self.policy.exists())
        self.assertTrue((self.units / LEGACY[2]).exists())
        self.clear()
        r = self.ctl("migrate")
        calls = self.calls()

        def index(text):
            return next(i for i, c in enumerate(calls) if text in c)

        start = index("enable --now demiarch-newtab.socket")
        for u in LEGACY:
            self.assertTrue(any("disable --now" in c and u in c for c in calls[:start]), u)
            self.assertFalse(os.path.lexists(self.units / u))
            self.assertFalse(os.path.lexists(self.units / "default.target.wants" / u))
        last_disable = max(i for i, c in enumerate(calls) if "disable --now" in c)
        self.assertTrue(any("daemon-reload" in c for c in calls[last_disable:start]))
        self.assertGreater(index("theme colors"), start)
        self.assertTrue(self.marker.exists())
        self.assertEqual((old / "index.html.bak").read_bytes(), (old / "index.html").read_bytes())
        self.assertIn(str(old / "index.html.bak"), r.stdout)
        self.assertEqual(sorted(p.name for p in self.serve.iterdir()), ["gradient.css", "index.html"])
        self.assertIn("#111111", (self.serve / "gradient.css").read_text())

        self.install()
        self.assertTrue(self.policy.exists())
        (self.units / LEGACY[0]).write_text("recreated")
        self.clear()
        self.ctl("migrate")
        self.assertEqual(self.calls(), [])
        self.assertTrue((self.units / LEGACY[0]).exists())

    def test_unchanged_old_page_needs_no_backup(self):
        old = self.legacy()
        self.install()
        self.assertTrue((old / "index.html").exists())
        self.assertFalse((old / "index.html.bak").exists())
        self.assertTrue(self.policy.exists())

    def test_failed_stop_does_not_start_new_socket(self):
        self.legacy()
        self.install(DEMIARCH_NEWTAB_DEFERRED="1")
        r = self.ctl("migrate", ok=False, TEST_FAIL_SYSTEMCTL="disable")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("demiarch-newtab.socket", self.systemd()["active"])
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.policy.exists())
        self.ctl("migrate")
        self.assertTrue(self.marker.exists())

    def test_rebuild_runs_migration_and_writes_policy(self):
        self.legacy()
        self.install(DEMIARCH_NEWTAB_DEFERRED="1")
        source = (CORE / "tools/rebuild").read_text()
        function = source[source.index("retheme() {"):source.index("\nmain() {")]
        self.stub(self.home / ".config/hypr/wallpaper.sh", f'''#!/usr/bin/env bash
echo "wallpaper $*" >> "{self.base}/calls"
''')
        script = f'''set -euo pipefail
source "{CORE}/lib/common.sh"
source "{CORE}/lib/packages.sh"
state_get() {{ echo "$DEMIARCH_USER"; }}
{function}
retheme
'''
        self.clear()
        self.run_cmd(["bash", "-c", script])
        calls = self.calls()
        start = next(i for i, c in enumerate(calls) if "enable --now demiarch-newtab.socket" in c)
        theme = next(i for i, c in enumerate(calls) if c == "wallpaper theme")
        self.assertLess(start, theme)
        self.assertTrue(self.policy.exists())
        self.assertTrue(self.marker.exists())


class ToggleTests(Base):
    def setUp(self):
        super().setUp()
        self.install()
        self.other = self.policy.parent / "demiarch.json"
        self.other.write_text('{"ShowHomeButton": false, "RestoreOnStartup": 5}\n')
        self.clear()

    def cli(self, *args, **kw):
        return self.run_cmd([str(CORE / "tools/newtab"), *args], **kw)

    def status(self):
        return json.loads(self.cli("status", "--json").stdout)

    def assert_other_untouched(self):
        self.assertEqual(self.other.read_text(), '{"ShowHomeButton": false, "RestoreOnStartup": 5}\n')

    def test_off_then_on(self):
        on = self.status()
        self.assertTrue(on["enabled"])
        self.assertTrue(on["policy"])

        self.clear()
        self.cli("off")
        self.assertFalse(os.path.lexists(self.policy))
        for p in (self.root / "etc/brave").rglob("*.json"):
            if p.is_file():
                data = json.loads(p.read_text())
                self.assertNotIn("HomepageLocation", data)
                self.assertNotIn("HomepageIsNewTabPage", data)
        calls = self.calls()
        self.assertEqual(calls[0], "systemctl --user show-environment | policy=yes")
        self.assertEqual(calls[1], f"sudo -n -- {self.root}/usr/local/sbin/demiarch-newtab-policy off")
        self.assertIn("systemctl --user disable --now demiarch-newtab.socket demiarch-newtab.service | policy=no",
                      calls)
        self.assertNotIn("demiarch-newtab.socket", self.systemd()["active"])
        self.assertNotIn("demiarch-newtab.socket", self.systemd()["enabled"])
        off = self.status()
        self.assertFalse(off["enabled"])
        self.assertFalse(off["policy"])
        self.assertEqual(off["socket_active"], "inactive")
        self.assertIn("off:", off["last_action"])

        # Updates keep the user's choice.
        self.install()
        self.assertFalse(self.policy.exists())
        self.assertNotIn("demiarch-newtab.socket", self.systemd()["active"])

        self.clear()
        self.cli("on")
        self.assertTrue(self.policy.exists())
        self.assertIn("systemctl --user enable --now demiarch-newtab.socket | policy=yes", self.calls())
        self.assertIn("demiarch-newtab.socket", self.systemd()["enabled"])
        self.assertTrue(self.status()["enabled"])
        self.assert_other_untouched()

    def test_denied_elevation_changes_nothing(self):
        before = self.snapshot()
        r = self.cli("off", ok=False, TEST_DENY_SUDO="1")
        self.assertNotEqual(r.returncode, 0)
        after = self.snapshot()
        # The lock and the failure log are the only permitted writes.
        for key in set(before) | set(after):
            if not key.endswith(("newtab.log", "newtab.lock")):
                self.assertEqual(before.get(key), after.get(key), key)
        self.assertFalse(any("disable" in c for c in self.calls()))

        self.cli("off")
        self.clear()
        r = self.cli("on", ok=False, TEST_DENY_SUDO="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.policy.exists())
        self.assertNotIn("demiarch-newtab.socket", self.systemd()["active"])

    def test_policy_helper_requires_root(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        env = dict(self.env)
        env.pop("DEMIARCH_DESTDIR")
        r = subprocess.run([str(self.root / "usr/local/sbin/demiarch-newtab-policy"), "off"],
                           env=env, text=True, capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("run with sudo", r.stderr)

    def test_gui_uses_askpass(self):
        self.ctl("off", "--gui", SUDO_ASKPASS=str(self.base / "askpass"))
        sudo = [c for c in self.calls() if c.startswith("sudo ")]
        self.assertTrue(sudo[0].startswith("sudo -k -A -- "))
        self.clear()
        r = self.ctl("on", "--gui", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.policy.exists())

    def test_restart_message_only_after_successful_change(self):
        notice = "Restart Brave to apply."
        for action in ("off", "on", "toggle"):
            r = self.cli(action)
            self.assertEqual(r.stdout.count(notice), 1)
            dry = self.cli(action, "--dry-run")
            self.assertNotIn(notice, dry.stdout + dry.stderr)
        failed = self.cli("on", ok=False, TEST_DENY_SUDO="1")
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn(notice, failed.stdout + failed.stderr)
        self.assertNotIn(notice, self.cli("status").stdout)
        self.assertFalse(any("brave" in c.lower() and c.startswith("systemctl ") for c in self.calls()))

    def test_settings_status_shows_restart_message(self):
        import importlib.util
        from unittest import mock

        path = CORE / "desktops/shared/hypr/newtab_settings.py"
        spec = importlib.util.spec_from_file_location("newtab_settings_test", path)
        settings = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(settings)
        ly = mock.Mock()
        ly.create_askpass_wrapper.return_value = str(self.base / "askpass")
        real_run = subprocess.run

        def run(args, **kwargs):
            if kwargs.get("env") is not None and len(args) > 1 and str(args[1]).endswith("newtab.py"):
                kwargs["env"] = dict(self.env, SUDO_ASKPASS=kwargs["env"]["SUDO_ASKPASS"])
            return real_run(args, **kwargs)

        with mock.patch.object(settings, "load_askpass", return_value=ly), \
                mock.patch.object(settings.subprocess, "run", side_effect=run):
            for on in (False, True):
                ok, message = settings.run_elevated(on, "test-password")
                self.assertTrue(ok, message)
                self.assertEqual(message, f"Themed new-tab page: {'on' if on else 'off'}. Restart Brave to apply.")
            self.env["TEST_DENY_SUDO"] = "1"
            ok, message = settings.run_elevated(False, "test-password")
            self.assertFalse(ok)
            self.assertNotIn("Restart Brave to apply.", message)

    def test_no_terminal_uses_noninteractive_sudo(self):
        helper = f"{self.root}/usr/local/sbin/demiarch-newtab-policy"
        before = self.snapshot()
        for action in ("off", "on"):
            self.clear()
            r = self.cli(action, ok=False, TEST_DENY_SUDO="1")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("This needs administrator rights. Run it from a terminal, or use Settings.", r.stderr)
            self.assertEqual([c.split(" | ")[0] for c in self.calls() if c.startswith("sudo ")],
                             [f"sudo -n -- {helper} {action}"])
        after = self.snapshot()
        for key in set(before) | set(after):
            if not key.endswith(("newtab.log", "newtab.lock")):
                self.assertEqual(before.get(key), after.get(key), key)

        self.clear()
        r = self.cli("off")
        self.assertEqual(r.returncode, 0)
        self.clear()
        self.cli("on", SUDO_ASKPASS=str(self.base / "askpass"))
        self.assertIn(f"sudo -A -- {helper} on", self.calls())

    def test_terminal_keeps_interactive_sudo(self):
        master, slave = os.openpty()
        try:
            for extra in ({}, {"SUDO_ASKPASS": str(self.base / "askpass")}):
                self.clear()
                r = subprocess.run([str(CORE / "tools/newtab"), "off"], env=dict(self.env, **extra),
                                   stdin=slave, capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual([c.split(" | ")[0] for c in self.calls() if c.startswith("sudo ")],
                                 [f"sudo -- {self.root}/usr/local/sbin/demiarch-newtab-policy off"])
        finally:
            os.close(master)
            os.close(slave)

    def test_dry_run_changes_nothing(self):
        before = self.snapshot()
        state = self.systemd()
        for args in (("off", "--dry-run"), ("on", "--dry-run"), ("toggle", "-n")):
            r = self.cli(*args)
            self.assertIn("would", r.stdout)
        self.install(DEMIARCH_DRY_RUN="1")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.systemd(), state)
        self.assertFalse(any(c.startswith("sudo") for c in self.calls()))


class HandlerTests(Base):
    def setUp(self):
        super().setUp()
        self.install()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        launcher = (
            "import os, sys\n"
            "fd = int(sys.argv[1])\n"
            "if fd != 3:\n"
            " os.dup2(fd, 3); os.close(fd)\n"
            "os.set_inheritable(3, True)\n"
            "os.environ['LISTEN_PID'] = str(os.getpid())\n"
            "os.environ['LISTEN_FDS'] = '1'\n"
            "os.execv(sys.executable, [sys.executable, sys.argv[2], sys.argv[3]])\n"
        )
        fd = self.sock.fileno()
        self.proc = subprocess.Popen(
            [sys.executable, "-c", launcher, str(fd), str(SRC / "server.py"), str(self.serve)],
            env=self.env, pass_fds=(fd,), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(self.stop)

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stderr.close()
        self.sock.close()

    def request(self, method, path):
        deadline = time.time() + 5
        while True:
            try:
                c = socket.create_connection(("127.0.0.1", self.port), timeout=5)
                c.sendall(f"{method} {path} HTTP/1.1\nHost: 127.0.0.1\nConnection: close\n\n".encode())
                data = b""
                while True:
                    chunk = c.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                c.close()
                break
            except ConnectionError:
                if self.proc.poll() is not None or time.time() > deadline:
                    self.fail("server exited: " + (self.proc.stderr.read().decode()
                                                   if self.proc.poll() is not None else ""))
        head, body = data.split(bytes([13, 10, 13, 10]), 1)
        lines = head.decode().splitlines()
        headers = {k.lower(): v.strip() for k, v in (l.split(":", 1) for l in lines[1:])}
        self.assertEqual(headers.get("cache-control"), "no-store")
        return int(lines[0].split()[1]), headers, body

    def test_routes(self):
        for path, name, kind in (("/", "index.html", "text/html"),
                                 ("/index.html", "index.html", "text/html"),
                                 ("/gradient.css", "gradient.css", "text/css")):
            code, headers, body = self.request("GET", path)
            self.assertEqual(code, 200)
            self.assertTrue(headers["content-type"].startswith(kind))
            self.assertEqual(body, (self.serve / name).read_bytes())
            code, headers, body = self.request("HEAD", path)
            self.assertEqual(code, 200)
            self.assertEqual(body, b"")
            self.assertEqual(int(headers["content-length"]), len((self.serve / name).read_bytes()))

    def test_other_paths_and_methods(self):
        for path in ("/missing", "/favicon.ico", "/newtab/", "/index.html/", "/../index.html",
                     "/%2e%2e/index.html", "/%2e%2e%2findex.html", "//index.html",
                     "/server.py", "/etc/passwd"):
            with self.subTest(path=path):
                code, _, body = self.request("GET", path)
                self.assertEqual(code, 404)
                self.assertNotIn(b"Directory listing", body)
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "CUSTOM"):
            with self.subTest(method=method):
                code, headers, _ = self.request(method, "/")
                self.assertEqual(code, 405)
                self.assertEqual(headers.get("allow"), "GET, HEAD")


if __name__ == "__main__":
    unittest.main(verbosity=2)
