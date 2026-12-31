#!/usr/bin/env python3
"""Tests for #519: custom user-supplied demiarch-cursor packs.

Runs cursor.sh pack ... against a temporary HOME with mock hyprctl, so nothing touches
the real session. The GTK3 window check needs a display; it re-runs itself under
xvfb-run when DISPLAY is not set.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.dirname(TESTS_DIR)
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
CURSOR_SH = os.path.join(HYPR_DIR, "cursor.sh")

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"ok   {name}")
        passed += 1
    else:
        print(f"FAIL {name}" + (f" ({detail})" if detail else ""))
        failed += 1


def png_bytes(size=32, radius=10, color=(255, 255, 255), alpha=True):
    """A filled disc on a transparent (or white) background."""
    rows = []
    c = (size - 1) / 2.0
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            inside = ((x - c) ** 2 + (y - c) ** 2) ** 0.5 <= radius
            if inside:
                row += bytes(color) + (b"\xff" if alpha else b"")
            else:
                row += (b"\x00\x00\x00\x00" if alpha else b"\xff\xff\xff")
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6 if alpha else 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class Env:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-519-", dir="/workspace")
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config")
        self.state = os.path.join(self.home, ".local", "state")
        self.bin = os.path.join(self.tmp, "bin")
        self.src = os.path.join(self.tmp, "src")
        for d in (self.home, self.cfg, self.state, self.bin, self.src):
            os.makedirs(d, exist_ok=True)
        hyprctl = os.path.join(self.bin, "hyprctl")
        with open(hyprctl, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\nexit 0\n")
        os.chmod(hyprctl, 0o755)

    def env(self):
        env = dict(os.environ)
        env.update(
            HOME=self.home,
            XDG_CONFIG_HOME=self.cfg,
            XDG_STATE_HOME=self.state,
            XDG_DATA_HOME=os.path.join(self.home, ".local", "share"),
            PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
        )
        env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        return env

    def run(self, *args):
        return subprocess.run(["bash", CURSOR_SH, *args], env=self.env(), capture_output=True, text=True, timeout=60)

    @property
    def packs(self):
        return os.path.join(self.cfg, "demiarch", "cursors")

    @property
    def json_path(self):
        return os.path.join(self.cfg, "demiarch", "hyprland-settings.json")

    @property
    def lua_path(self):
        return os.path.join(self.cfg, "demiarch", "hyprland-settings.lua")

    def overrides(self):
        try:
            with open(self.json_path, encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return {}

    def lua(self):
        try:
            with open(self.lua_path, encoding="utf-8") as fh:
                return fh.read()
        except FileNotFoundError:
            return ""

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def make_pack(path, states=("default", "pointer"), manifest=None, color=(255, 255, 255)):
    os.makedirs(path, exist_ok=True)
    for s in states:
        with open(os.path.join(path, s + ".png"), "wb") as fh:
            fh.write(png_bytes(color=color))
    if manifest is not None:
        with open(os.path.join(path, "cursor.json"), "w", encoding="utf-8") as fh:
            fh.write(manifest if isinstance(manifest, str) else json.dumps(manifest))
    return path


def make_tar(src_dir, archive, arcname):
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(src_dir, arcname=arcname)
    return archive


def make_zip(src_dir, archive, arcname):
    with zipfile.ZipFile(archive, "w") as zf:
        for current, _dirs, files in os.walk(src_dir):
            for f in files:
                full = os.path.join(current, f)
                zf.write(full, os.path.join(arcname, os.path.relpath(full, src_dir)))
    return archive


def jout(res):
    try:
        return json.loads(res.stdout)
    except ValueError:
        return None


def main():
    env = Env()
    try:
        # ── help and empty status ──
        res = env.run("pack", "--help")
        check("help: pack --help lists status, list, validate, install, select, remove, log",
              res.returncode == 0 and all(w in res.stdout for w in ("status", "list", "validate", "install", "select", "remove", "log", "--dry-run")), res.stdout + res.stderr)
        res = env.run("pack", "status")
        check("status: no packs, built-in shapes active", res.returncode == 0 and "active: builtin" in res.stdout and "0 installed" in res.stdout, res.stdout + res.stderr)
        res = env.run("pack", "list")
        check("list: empty list says no packs installed", res.returncode == 0 and "no packs installed" in res.stdout, res.stdout)
        res = env.run("pack", "log")
        check("log: none before any action", res.returncode == 0 and "last: none" in res.stdout, res.stdout)
        res = env.run("pack", "bogus")
        check("cli: unknown pack command exits 1 with usage", res.returncode == 1 and "cursor.sh pack" in res.stderr, res.stderr)

        # ── validate a folder ──
        good = make_pack(os.path.join(env.src, "dots"), manifest={"name": "Dots", "hotspot": [0.5, 0.5], "color_mode": "mask"})
        res = env.run("pack", "validate", good)
        check("validate: a valid folder passes and reports built-in fallbacks", res.returncode == 0 and res.stdout.startswith("valid") and "built-in fallbacks" in res.stdout, res.stdout + res.stderr)
        check("validate: short output (one line plus warnings)", len([l for l in res.stdout.splitlines() if l]) <= 3, res.stdout)
        check("validate: does not install", not os.path.exists(os.path.join(env.packs, "dots")))

        # ── install from a folder, dry run first ──
        res = env.run("pack", "install", good, "--dry-run")
        check("install --dry-run: reports would install and writes nothing", res.returncode == 0 and "would install dots" in res.stdout and not os.path.exists(os.path.join(env.packs, "dots")), res.stdout + res.stderr)
        res = env.run("pack", "install", good)
        check("install: folder install copies the pack", res.returncode == 0 and "installed dots" in res.stdout and os.path.isfile(os.path.join(env.packs, "dots", "default.png")), res.stdout + res.stderr)
        res = env.run("pack", "install", good)
        check("install: existing pack needs --replace", res.returncode != 0 and "--replace" in res.stderr, res.stderr)
        res = env.run("pack", "install", good, "--replace")
        check("install --replace: replaces the installed pack", res.returncode == 0 and "replaced dots" in res.stdout, res.stdout + res.stderr)
        res = env.run("pack", "log")
        check("log: records the last install", res.returncode == 0 and "install" in res.stdout and "dots" in res.stdout, res.stdout)

        # ── archives ──
        tpack = make_pack(os.path.join(env.src, "tarpack"), states=("default", "text"))
        tgz = make_tar(tpack, os.path.join(env.src, "tarpack.tar.gz"), "tarpack")
        res = env.run("pack", "validate", tgz)
        check("validate: .tar.gz archive validates without installing", res.returncode == 0 and res.stdout.startswith("valid") and not os.path.exists(os.path.join(env.packs, "tarpack")), res.stdout + res.stderr)
        res = env.run("pack", "install", tgz)
        check("install: .tar.gz archive installs", res.returncode == 0 and os.path.isfile(os.path.join(env.packs, "tarpack", "text.png")), res.stdout + res.stderr)
        zpack = make_pack(os.path.join(env.src, "zippack"), states=("default", "move"))
        zp = make_zip(zpack, os.path.join(env.src, "zippack.zip"), "zippack")
        res = env.run("pack", "install", zp, "--name", "zipped")
        check("install: .zip archive installs under --name", res.returncode == 0 and os.path.isfile(os.path.join(env.packs, "zipped", "move.png")), res.stdout + res.stderr)
        res = env.run("pack", "list", "--json")
        data = jout(res)
        names = sorted(p["name"] for p in data) if isinstance(data, list) else []
        check("list --json: lists installed packs", res.returncode == 0 and names == ["dots", "tarpack", "zipped"], res.stdout + res.stderr)

        # ── select and persistence ──
        res = env.run("pack", "select", "dots", "--dry-run")
        check("select --dry-run: does not change the selection", res.returncode == 0 and "would select dots" in res.stdout and not env.overrides().get("plugin:demiarch_cursor:pack"), res.stdout + res.stderr)
        res = env.run("pack", "select", "dots")
        check("select: saves plugin:demiarch_cursor:pack in hyprland-settings.json", res.returncode == 0 and "selected dots" in res.stdout and env.overrides().get("plugin:demiarch_cursor:pack") == "dots", res.stdout + res.stderr + json.dumps(env.overrides()))
        check("select: generated Lua sets plugin.demiarch_cursor.pack", 'pack = "dots"' in env.lua() and "demiarch_cursor" in env.lua(), env.lua())
        res = env.run("set", "size", "40")
        check("persistence: cursor.sh set size 40 keeps the selected pack", res.returncode == 0 and env.overrides().get("plugin:demiarch_cursor:pack") == "dots" and env.overrides().get("plugin:demiarch_cursor:size") == 40 and 'pack = "dots"' in env.lua(), res.stdout + res.stderr + json.dumps(env.overrides()))
        res = env.run("pack", "status")
        check("status: marks the active pack", res.returncode == 0 and "active: dots" in res.stdout and "* dots" in res.stdout and "install" in res.stdout or "select" in res.stdout, res.stdout)
        res = env.run("pack", "status", "--json")
        st = jout(res) or {}
        check("status --json: active pack and last action", st.get("active") == "dots" and isinstance(st.get("last_action"), dict) and st["last_action"].get("action") == "select", res.stdout)
        res = env.run("pack", "select", "missing")
        check("select: unknown pack is refused", res.returncode != 0 and env.overrides().get("plugin:demiarch_cursor:pack") == "dots", res.stderr)
        res = env.run("pack", "select", "../dots")
        check("select: a path is refused", res.returncode != 0, res.stderr)

        # ── remove ──
        res = env.run("pack", "remove", "tarpack", "--dry-run")
        check("remove --dry-run: keeps the pack", res.returncode == 0 and "would remove tarpack" in res.stdout and os.path.isdir(os.path.join(env.packs, "tarpack")), res.stdout + res.stderr)
        res = env.run("pack", "remove", "dots")
        check("remove: removing the active pack falls back to built-in shapes", res.returncode == 0 and "built-in shapes restored" in res.stdout and not os.path.exists(os.path.join(env.packs, "dots")) and env.overrides().get("plugin:demiarch_cursor:pack") in (None, "", "builtin") and 'pack = "dots"' not in env.lua(), res.stdout + res.stderr + json.dumps(env.overrides()))
        res = env.run("pack", "status")
        check("status: built-in shapes active after removing the active pack", "active: builtin" in res.stdout, res.stdout)
        res = env.run("pack", "remove", "tarpack")
        check("remove: inactive pack removed", res.returncode == 0 and not os.path.exists(os.path.join(env.packs, "tarpack")), res.stdout + res.stderr)
        res = env.run("pack", "select", "zipped")
        res = env.run("pack", "select", "builtin")
        check("select builtin: returns to built-in shapes", res.returncode == 0 and env.overrides().get("plugin:demiarch_cursor:pack") in (None, "", "builtin"), res.stdout + res.stderr + json.dumps(env.overrides()))

        # ── security and validation ──
        bad = os.path.join(env.src, "bad")
        os.makedirs(bad)
        evil = os.path.join(env.src, "evil.tar.gz")
        payload = png_bytes()
        with tarfile.open(evil, "w:gz") as tf:
            info = tarfile.TarInfo("../escape.png")
            info.size = len(payload)
            import io
            tf.addfile(info, io.BytesIO(payload))
            info = tarfile.TarInfo("default.png")
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
        res = env.run("pack", "install", evil)
        escaped = os.path.exists(os.path.join(env.packs, "escape.png")) or os.path.exists(os.path.join(env.cfg, "demiarch", "escape.png")) or os.path.exists(os.path.join(env.tmp, "escape.png"))
        check("security: archive path traversal is refused and writes nothing outside", res.returncode != 0 and not escaped, res.stdout + res.stderr)

        sym = make_pack(os.path.join(env.src, "sympack"))
        os.symlink("/etc/passwd", os.path.join(sym, "text.png"))
        res = env.run("pack", "install", sym)
        check("security: a pack with a symlinked image is refused", res.returncode != 0 and not os.path.exists(os.path.join(env.packs, "sympack")), res.stdout + res.stderr)
        real = make_pack(os.path.join(env.src, "realpack"))
        link = os.path.join(env.src, "linkpack")
        os.symlink(real, link)
        res = env.run("pack", "install", link)
        check("security: a symlinked pack folder is refused", res.returncode != 0 and not os.path.exists(os.path.join(env.packs, "linkpack")), res.stdout + res.stderr)
        outside = os.path.join(env.src, "outsidepack")
        make_pack(outside)
        os.remove(os.path.join(outside, "pointer.png"))
        os.symlink("../../realpack/pointer.png", os.path.join(outside, "pointer.png"))
        res = env.run("pack", "validate", outside)
        check("security: an image symlink leaving the pack is refused", res.returncode != 0, res.stdout + res.stderr)

        cases = {
            "badjson": ("{not json", ("default",), "manifest: invalid cursor.json is refused"),
            "badmode": ({"color_mode": "rainbow"}, ("default",), "manifest: unknown color_mode is refused"),
            "badhot": ({"hotspot": [1.5, 0.2]}, ("default",), "hotspot: normalized hotspot outside 0-1 is refused"),
            "strhot": ({"hotspot": "middle"}, ("default",), "hotspot: non-list hotspot is refused"),
            "badscale": ({"scale": 9}, ("default",), "manifest: scale outside 0.25-2 is refused"),
            "missingimg": ({"states": {"text": "nope.png"}}, ("default",), "slots: a state naming a missing image is refused"),
            "escapeimg": ({"states": {"default": "../realpack/default.png"}}, ("pointer",), "security: a manifest image outside the pack is refused"),
        }
        for name, (manifest, states, label) in cases.items():
            p = make_pack(os.path.join(env.src, name), states=states, manifest=manifest)
            res = env.run("pack", "validate", p)
            res2 = env.run("pack", "install", p)
            check(label, res.returncode != 0 and res2.returncode != 0 and not os.path.exists(os.path.join(env.packs, name)), res.stdout + res.stderr + res2.stderr)
        empty = os.path.join(env.src, "emptypack")
        os.makedirs(empty)
        with open(os.path.join(empty, "cursor.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        res = env.run("pack", "validate", empty)
        check("slots: a pack without cursor images is refused", res.returncode != 0, res.stdout)
        notpng = make_pack(os.path.join(env.src, "notpng"), states=("default",))
        with open(os.path.join(notpng, "pointer.png"), "wb") as fh:
            fh.write(b"<svg></svg>")
        res = env.run("pack", "validate", notpng)
        check("images: a non-PNG image is refused", res.returncode != 0 and "PNG" in res.stdout, res.stdout)
        small = make_pack(os.path.join(env.src, "smallpack"), states=())
        with open(os.path.join(small, "default.png"), "wb") as fh:
            fh.write(png_bytes(size=4, radius=1))
        res = env.run("pack", "validate", small)
        check("images: an image smaller than 8 pixels is refused", res.returncode != 0, res.stdout)
        alt = make_pack(os.path.join(env.src, "altpack"), states=("default", "ns-resize"))
        res = env.run("pack", "validate", alt, "--json")
        rep = (jout(res) or [{}])[0]
        check("slots: ns-resize.png is accepted for resize-ns", res.returncode == 0 and "resize-ns" in rep.get("states", {}), res.stdout + res.stderr)
        res = env.run("pack", "install", good, "--name", "../bad")
        check("security: --name with a path is refused", res.returncode != 0, res.stderr)
        res = env.run("pack", "install", good, "--name", "builtin")
        check("names: 'builtin' is reserved", res.returncode != 0, res.stderr)

        # ── wiring ──
        for mode in ("floating", "tiling"):
            text = open(os.path.join(CORE_DIR, "desktops", mode, "profile.conf"), encoding="utf-8").read()
            check(f"profile ({mode}): cursor_packs.py is linked next to cursor-settings.py", "shared/hypr/cursor_packs.py:hypr/cursor_packs.py" in text)
        runners = open(os.path.join(TESTS_DIR, "run-all.sh"), encoding="utf-8").read()
        check("run-all.sh: registers test-cursor-packs-519", "test-cursor-packs-519" in runners)

        gui_check(env)
    finally:
        env.cleanup()
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


def gui_check(env):
    if not os.environ.get("DISPLAY"):
        if shutil.which("xvfb-run") and not os.environ.get("DEMIARCH_519_XVFB"):
            sub = dict(os.environ, DEMIARCH_519_XVFB="1")
            res = subprocess.run(["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)], env=sub, capture_output=True, text=True, timeout=90)
            # Only the GUI part is meaningful here; report its GUI lines.
            for line in res.stdout.splitlines():
                if "GTK3" in line or "UI proximity" in line:
                    check(line[5:].split(" (")[0] if line.startswith(("ok   ", "FAIL ")) else line, line.startswith("ok"), line)
            if "GTK3" not in res.stdout:
                check("GTK3 window: xvfb-run re-run produced GUI results", False, res.stdout[-500:] + res.stderr[-500:])
            return
        check("GTK3 window: skipped (no DISPLAY and no xvfb-run)", False)
        return
    pack_dir = os.path.join(env.packs, "guipack")
    make_pack(pack_dir)
    old = {k: os.environ.get(k) for k in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "PATH")}
    os.environ.update({k: v for k, v in env.env().items() if k in old})
    try:
        import importlib.machinery
        import importlib.util

        sys.path.insert(0, HYPR_DIR)
        loader = importlib.machinery.SourceFileLoader("cursor_settings_519", os.path.join(HYPR_DIR, "cursor-settings.py"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        import demiarch_gtk as dg
        from gi.repository import Gtk

        dg.init("demiarch-cursor-packs-test")
        Gtk.main = lambda: None
        mod.run_gui()
        while Gtk.events_pending():
            Gtk.main_iteration()
        windows = [w for w in Gtk.Window.list_toplevels() if isinstance(w, dg.SettingsWindow)]
        check("GTK3 window: Cursor settings window opens", len(windows) == 1, str(len(windows)))
        if not windows:
            return
        win = windows[0]
        cards, labels, buttons, radios = [], [], [], []

        def walk(widget):
            if isinstance(widget, Gtk.Label):
                labels.append(widget.get_text())
            if isinstance(widget, Gtk.Button):
                buttons.append(widget)
            if isinstance(widget, Gtk.RadioButton):
                radios.append(widget)
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    if "demiarch-card" in c.get_style_context().list_classes():
                        cards.append(c)
                    walk(c)

        walk(win)
        check("GTK3 window: five cards including demiarch-cursor packs and cursor trails", len(cards) == 5 and "demiarch-cursor packs" in labels and "Cursor trails" in labels, f"{len(cards)} cards")
        blabels = [b.get_label() for b in buttons]
        check("GTK3 window: pack import buttons are shown", "Import pack archive..." in blabels and "Import pack folder..." in blabels, str(blabels))
        pack_radios = {r.get_label(): r for r in radios}
        check("GTK3 window: pack list shows Built-in shapes and the installed pack", "Built-in shapes" in pack_radios and "guipack" in pack_radios, str(sorted(pack_radios)))
        if "guipack" in pack_radios:
            pack_radios["guipack"].set_active(True)
            while Gtk.events_pending():
                Gtk.main_iteration()
            check("GTK3 window: choosing a pack saves plugin:demiarch_cursor:pack", env.overrides().get("plugin:demiarch_cursor:pack") == "guipack", json.dumps(env.overrides()))
        # Selecting a pack rebuilds the list, so look the radios up again.
        radios = []
        walk(win)
        pack_radios = {r.get_label(): r for r in radios}
        if "Built-in shapes" in pack_radios:
            pack_radios["Built-in shapes"].set_active(True)
            while Gtk.events_pending():
                Gtk.main_iteration()
            check("GTK3 window: choosing Built-in shapes clears the pack", env.overrides().get("plugin:demiarch_cursor:pack") in (None, "", "builtin"), json.dumps(env.overrides()))
        win.destroy()
    except Exception as err:  # noqa: BLE001
        check("GTK3 window: opens without error", False, repr(err))
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


if __name__ == "__main__":
    raise SystemExit(main())
