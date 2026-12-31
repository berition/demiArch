#!/usr/bin/env python3
"""Tests for #516: Cursor settings panel, cursor theme switching, and theme import.

Runs cursor.sh / cursor-settings.py against a temporary HOME with mock hyprctl and
gsettings, so nothing touches the real session. The GTK3 window check runs under Xvfb
when this script is started with xvfb-run.
"""
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.dirname(TESTS_DIR)
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
CURSOR_SH = os.path.join(HYPR_DIR, "cursor.sh")
STORE_PY = os.path.join(HYPR_DIR, "hyprland-settings.py")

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


class Env:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-516-", dir="/workspace")
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config")
        self.data = os.path.join(self.home, ".local", "share")
        self.system = os.path.join(self.tmp, "system-icons")
        self.bin = os.path.join(self.tmp, "bin")
        self.log = os.path.join(self.tmp, "calls.log")
        for d in (self.home, self.cfg, self.data, self.system, self.bin):
            os.makedirs(d, exist_ok=True)
        for tool in ("hyprctl", "gsettings"):
            path = os.path.join(self.bin, tool)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(f'#!/usr/bin/env bash\nprintf "{tool} %s\\n" "$*" >> "{self.log}"\nexit 0\n')
            os.chmod(path, 0o755)
        make_xcursor(os.path.join(self.system, "Adwaita"))

    def env(self, live=False):
        env = dict(os.environ)
        env.update(
            HOME=self.home,
            XDG_CONFIG_HOME=self.cfg,
            XDG_DATA_HOME=self.data,
            XDG_DATA_DIRS=self.system + os.pathsep + (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"),
            PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
        )
        env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        if live:
            env["HYPRLAND_INSTANCE_SIGNATURE"] = "test"
        return env

    def run(self, *args, live=False):
        return subprocess.run(
            ["bash", CURSOR_SH, *args], env=self.env(live), capture_output=True, text=True, timeout=60
        )

    def store_run(self, *args):
        return subprocess.run(
            ["python3", STORE_PY, *args], env=self.env(), capture_output=True, text=True, timeout=60
        )

    @property
    def json_path(self):
        return os.path.join(self.cfg, "demiarch", "hyprland-settings.json")

    @property
    def lua_path(self):
        return os.path.join(self.cfg, "demiarch", "hyprland-settings.lua")

    @property
    def icons(self):
        return os.path.join(self.data, "icons")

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

    def calls(self):
        try:
            with open(self.log, encoding="utf-8") as fh:
                return fh.read()
        except FileNotFoundError:
            return ""

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def make_xcursor(path, symlink=True):
    os.makedirs(os.path.join(path, "cursors"), exist_ok=True)
    with open(os.path.join(path, "index.theme"), "w", encoding="utf-8") as fh:
        fh.write("[Icon Theme]\nName=Test\n")
    with open(os.path.join(path, "cursors", "default"), "w", encoding="utf-8") as fh:
        fh.write("x")
    link = os.path.join(path, "cursors", "left_ptr")
    if symlink and not os.path.lexists(link):
        os.symlink("default", link)


def make_hyprcursor(path):
    os.makedirs(os.path.join(path, "hyprcursors"), exist_ok=True)
    with open(os.path.join(path, "manifest.hl"), "w", encoding="utf-8") as fh:
        fh.write("name = Test\n")


def tar_add(tf, name, data=b"x", kind=tarfile.REGTYPE, link=""):
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = link
    if kind == tarfile.REGTYPE:
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    else:
        tf.addfile(info)


def tar_theme(tf, prefix):
    tar_add(tf, prefix + "index.theme", b"[Icon Theme]\n")
    tar_add(tf, prefix + "cursors/default", b"x")
    tar_add(tf, prefix + "cursors/left_ptr", kind=tarfile.SYMTYPE, link="default")


def write_tar(path, build, mode="w:gz"):
    with tarfile.open(path, mode) as tf:
        build(tf)


def names(env):
    res = env.run("list", "--json")
    return {t["name"]: t for t in json.loads(res.stdout)} if res.returncode == 0 else {}


def status(env):
    res = env.run("status", "--json")
    return json.loads(res.stdout) if res.returncode == 0 else {}


def installed_names(env):
    try:
        return sorted(n for n in os.listdir(env.icons) if not n.startswith("."))
    except FileNotFoundError:
        return []


def main():
    env = Env()
    src = os.path.join(env.tmp, "src")
    os.makedirs(src)
    try:
        # ── status and list ──
        st = status(env)
        check(
            "status: defaults are demiarch-cursor on, size 0, morph 330, theme Adwaita, theme size 24",
            st.get("enabled") is True and st.get("size") == 0 and st.get("morph_ms") == 330
            and st.get("theme") == "Adwaita" and st.get("theme_size") == 24,
            json.dumps(st),
        )
        res = env.run("status")
        check("status: plain text lists the settings", "demiarch-cursor: on" in res.stdout and "morph: 330" in res.stdout)

        make_xcursor(os.path.join(env.data, "icons", "Mine"))
        make_hyprcursor(os.path.join(env.home, ".icons", "Hy"))
        os.makedirs(os.path.join(env.data, "icons", "NotATheme"))
        found = names(env)
        check(
            "list: finds Xcursor and Hyprcursor themes in ~/.local/share/icons, ~/.icons and system icons",
            found.get("Mine", {}).get("kinds") == ["xcursor"]
            and found.get("Hy", {}).get("kinds") == ["hyprcursor"]
            and found.get("Adwaita", {}).get("scope") == "system"
            and "NotATheme" not in found,
            json.dumps(found),
        )
        check(
            "list: user themes are removable, system themes are not",
            found.get("Mine", {}).get("removable") is True and found.get("Adwaita", {}).get("removable") is False,
        )
        res = env.run("list")
        check("list: plain text marks the active theme", "* Adwaita" in res.stdout and "Mine" in res.stdout)

        # ── set / reset through the Advanced store ──
        res = env.run("set", "enabled", "off", live=True)
        ov = env.overrides()
        check(
            "set enabled off: saved in hyprland-settings.json and guarded in the generated Lua",
            res.returncode == 0 and ov.get("plugin:demiarch_cursor:enabled") is False
            and 'hl.get_config("plugin.demiarch_cursor.enabled") ~= nil' in env.lua()
            and "enabled = false" in env.lua(),
            res.stderr,
        )
        check("set enabled off (in Hyprland): reloads and applies the theme cursor", "hyprctl reload" in env.calls() and "hyprctl setcursor Adwaita 24" in env.calls(), env.calls())
        env.run("set", "size", "36")
        env.run("set", "morph", "150")
        ov = env.overrides()
        check(
            "set size and morph: saved in the same store as Advanced",
            ov.get("plugin:demiarch_cursor:size") == 36 and ov.get("plugin:demiarch_cursor:morph_ms") == 150,
            json.dumps(ov),
        )
        res = env.run("set", "size", "5")
        check("set size 5: refused (0 or 12-128)", res.returncode != 0 and env.overrides().get("plugin:demiarch_cursor:size") == 36)
        res = env.run("set", "morph", "5000")
        check("set morph 5000: refused (0-1000)", res.returncode != 0)

        res = env.store_run("set", "plugin:demiarch_cursor:morph_ms", "420")
        check(
            "Advanced set morph_ms shows in Cursor status (single source of truth)",
            res.returncode == 0 and status(env).get("morph_ms") == 420,
            res.stderr,
        )
        env.run("set", "morph", "200")
        res = env.store_run("get", "plugin:demiarch_cursor:morph_ms")
        check("Cursor set morph shows in Advanced get", res.stdout.strip() == "200", res.stdout)
        env.store_run("set", "general:border_size", "5")
        env.run("set", "enabled", "on")
        check("Cursor writes keep unrelated Advanced overrides", env.overrides().get("general:border_size") == 5)

        res = env.run("set", "theme", "Mine", live=True)
        lua = env.lua()
        check(
            "set theme Mine: saved in the store and written as hl.env lines",
            res.returncode == 0 and env.overrides().get("demiarch:cursor:theme") == "Mine"
            and 'hl.env("XCURSOR_THEME", "Mine")' in lua and 'hl.env("HYPRCURSOR_THEME", "Mine")' in lua,
            res.stderr + lua,
        )
        if shutil.which("luac"):
            parsed = subprocess.run(["luac", "-p", env.lua_path], capture_output=True, text=True)
            check("generated Lua with cursor theme parses", parsed.returncode == 0, parsed.stderr)
        gtk3 = os.path.join(env.cfg, "gtk-3.0", "settings.ini")
        gtk4 = os.path.join(env.cfg, "gtk-4.0", "settings.ini")
        text3 = open(gtk3, encoding="utf-8").read() if os.path.exists(gtk3) else ""
        text4 = open(gtk4, encoding="utf-8").read() if os.path.exists(gtk4) else ""
        check("set theme: GTK 3 and GTK 4 settings.ini get the cursor theme and size", "gtk-cursor-theme-name=Mine" in text3 and "gtk-cursor-theme-name=Mine" in text4 and "gtk-cursor-theme-size=24" in text4 and "gtk-cursor-size=" not in text3 + text4, text3 + text4)
        idx = os.path.join(env.home, ".icons", "default", "index.theme")
        check("set theme: ~/.icons/default/index.theme inherits the theme", os.path.exists(idx) and "Inherits=Mine" in open(idx, encoding="utf-8").read())
        envd = os.path.join(env.cfg, "environment.d", "90-demiarch-cursor.conf")
        check("set theme: environment.d carries XCURSOR/HYPRCURSOR theme", os.path.exists(envd) and "XCURSOR_THEME=Mine" in open(envd, encoding="utf-8").read())
        calls = env.calls()
        check("set theme: gsettings and hyprctl setcursor use the theme", "gsettings set org.gnome.desktop.interface cursor-theme Mine" in calls and "hyprctl setcursor Mine" in calls, calls)

        res = env.run("set", "theme-size", "48")
        check(
            "set theme-size 48: saved and written as hl.env size lines",
            res.returncode == 0 and env.overrides().get("demiarch:cursor:theme_size") == 48
            and 'hl.env("XCURSOR_SIZE", "48")' in env.lua() and 'hl.env("HYPRCURSOR_SIZE", "48")' in env.lua()
            and "gtk-cursor-theme-size=48" in open(gtk3, encoding="utf-8").read(),
            res.stderr,
        )
        res = env.run("set", "theme", "DoesNotExist")
        check("set theme: unknown theme refused", res.returncode != 0 and env.overrides().get("demiarch:cursor:theme") == "Mine")
        res = env.run("set", "theme", "../../etc")
        check("set theme: path-like name refused", res.returncode != 0)

        # Advanced keeps the theme when it writes
        env.store_run("set", "decoration:rounding", "9")
        check("Advanced writes keep the cursor theme override", env.overrides().get("demiarch:cursor:theme") == "Mine")

        os.remove(gtk3)
        res = env.run("apply")
        check("apply: rewrites GTK settings from the saved theme", res.returncode == 0 and "gtk-cursor-theme-name=Mine" in open(gtk3, encoding="utf-8").read(), res.stderr)

        res = env.run("reset", "theme")
        check("reset theme: back to Adwaita and hl.env lines removed", res.returncode == 0 and "demiarch:cursor:theme" not in env.overrides() and "XCURSOR_THEME" not in env.lua() and status(env).get("theme") == "Adwaita", res.stderr)
        res = env.run("reset", "all")
        ov = env.overrides()
        check("reset all: cursor overrides removed", not any(k.startswith(("plugin:demiarch_cursor", "demiarch:cursor")) for k in ov), json.dumps(ov))

        # ── import formats ──
        make_xcursor(os.path.join(src, "ThemeA"))
        make_xcursor(os.path.join(src, "wrap", "ThemeB"))
        make_xcursor(os.path.join(src, "multi", "One"))
        make_hyprcursor(os.path.join(src, "multi", "Two"))
        write_tar(os.path.join(src, "a.tar.gz"), lambda t: t.add(os.path.join(src, "ThemeA"), "ThemeA"))
        write_tar(os.path.join(src, "b.tar.xz"), lambda t: t.add(os.path.join(src, "wrap"), "wrap"), "w:xz")
        write_tar(os.path.join(src, "c.tar.bz2"), lambda t: t.add(os.path.join(src, "multi"), "multi"), "w:bz2")
        plain = os.path.join(src, "d.tar")
        write_tar(plain, lambda t: t.add(os.path.join(src, "ThemeA"), "ThemeA"), "w")
        have_zstd = shutil.which("zstd") is not None
        if have_zstd:
            subprocess.run(["zstd", "-q", "-f", plain, "-o", os.path.join(src, "d.tar.zst")], check=True)
        with zipfile.ZipFile(os.path.join(src, "e.zip"), "w") as zf:
            for root, dirs, files in os.walk(os.path.join(src, "wrap")):
                for d in dirs + files:
                    p = os.path.join(root, d)
                    if os.path.islink(p):
                        zi = zipfile.ZipInfo(os.path.relpath(p, src))
                        zi.create_system = 3
                        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
                        zf.writestr(zi, os.readlink(p))
                for f in files:
                    p = os.path.join(root, f)
                    if not os.path.islink(p):
                        zf.write(p, os.path.relpath(p, src))

        res = env.run("install", os.path.join(src, "a.tar.gz"), "--json")
        link = os.path.join(env.icons, "ThemeA", "cursors", "left_ptr")
        check(
            "install .tar.gz: theme installed, internal relative symlink kept",
            res.returncode == 0 and [t["name"] for t in json.loads(res.stdout)] == ["ThemeA"]
            and os.path.islink(link) and os.readlink(link) == "default",
            res.stderr,
        )
        check("install: installed theme folder is readable (0755)", stat.S_IMODE(os.stat(os.path.join(env.icons, "ThemeA")).st_mode) == 0o755)
        res = env.run("install", os.path.join(src, "b.tar.xz"))
        check("install .tar.xz: single wrapper folder unpacked to the theme", res.returncode == 0 and "ThemeB" in installed_names(env), res.stderr)
        res = env.run("install", os.path.join(src, "c.tar.bz2"))
        check("install .tar.bz2: multi-theme archive installs every theme", res.returncode == 0 and {"One", "Two"} <= set(installed_names(env)), res.stderr)
        check("install: Hyprcursor theme recognized", names(env).get("Two", {}).get("kinds") == ["hyprcursor"])
        if have_zstd:
            shutil.rmtree(os.path.join(env.icons, "ThemeA"))
            res = env.run("install", os.path.join(src, "d.tar.zst"))
            check("install .tar.zst: theme installed", res.returncode == 0 and "ThemeA" in installed_names(env), res.stderr)
        else:
            check("install .tar.zst: skipped (zstd not installed)", True)
        shutil.rmtree(os.path.join(env.icons, "ThemeB"))
        res = env.run("install", os.path.join(src, "e.zip"))
        link = os.path.join(env.icons, "ThemeB", "cursors", "left_ptr")
        check("install .zip: wrapper theme installed with its symlink", res.returncode == 0 and os.path.islink(link), res.stderr)
        res = env.run("install", os.path.join(src, "ThemeA"))
        check("install folder: replaces the existing user theme atomically", res.returncode == 0 and os.path.isfile(os.path.join(env.icons, "ThemeA", "index.theme")) and not any(n.startswith(".cursor-") for n in os.listdir(env.icons)), res.stderr)
        res = env.run("install", os.path.join(src, "wrap"))
        check("install folder: wrapper folder installs the theme inside", res.returncode == 0 and "ThemeB" in installed_names(env), res.stderr)
        res = env.run("install", os.path.join(src, "multi"))
        check("install folder: multi-theme folder installs every theme", res.returncode == 0, res.stderr)
        res = env.run("set", "theme", "Two")
        check("set theme: imported Hyprcursor theme can be selected", res.returncode == 0 and status(env).get("theme") == "Two", res.stderr)

        # ── security guards ──
        before = installed_names(env)

        def bad(name, build, mode="w:gz"):
            path = os.path.join(src, name)
            write_tar(path, build, mode)
            res = env.run("install", path)
            leftovers = [n for n in os.listdir(env.icons) if n.startswith(".cursor-")]
            return res.returncode != 0 and installed_names(env) == before and not leftovers, res.stderr.strip()

        def trav(t):
            tar_theme(t, "Evil/")
            tar_add(t, "Evil/../../escape", b"x")
        ok, err = bad("trav.tar.gz", trav)
        check("guard: ../ path traversal rejected", ok and not os.path.exists(os.path.join(env.data, "escape")) and not os.path.exists(os.path.join(env.home, "escape")), err)

        def absol(t):
            tar_theme(t, "Abs/")
            tar_add(t, "/tmp/demiarch-516-abs-escape", b"x")
        ok, err = bad("abs.tar.gz", absol)
        check("guard: absolute path rejected", ok and not os.path.exists("/tmp/demiarch-516-abs-escape"), err)

        def backslash(t):
            tar_theme(t, "Back/")
            tar_add(t, "Back\\..\\..\\escape", b"x")
        ok, err = bad("back.tar.gz", backslash)
        check("guard: backslash traversal rejected", ok, err)

        def esc_link(t):
            tar_theme(t, "Esc/")
            tar_add(t, "Esc/cursors/bad", kind=tarfile.SYMTYPE, link="../../../../etc/passwd")
        ok, err = bad("esc.tar.gz", esc_link)
        check("guard: symlink escaping the theme rejected", ok, err)

        def abs_link(t):
            tar_theme(t, "AbsL/")
            tar_add(t, "AbsL/cursors/bad", kind=tarfile.SYMTYPE, link="/etc/passwd")
        ok, err = bad("absl.tar.gz", abs_link)
        check("guard: absolute symlink rejected", ok, err)

        def chain(t):
            tar_theme(t, "Chain/")
            tar_add(t, "Chain/cursors/a", kind=tarfile.SYMTYPE, link="b")
            tar_add(t, "Chain/cursors/b", kind=tarfile.SYMTYPE, link="../../../outside")
        ok, err = bad("chain.tar.gz", chain)
        check("guard: symlink chain escaping the theme rejected", ok, err)

        def hard(t):
            tar_theme(t, "Hard/")
            tar_add(t, "Hard/cursors/h", kind=tarfile.LNKTYPE, link="../../outside")
        ok, err = bad("hard.tar.gz", hard)
        check("guard: hard link pointing outside rejected", ok, err)

        def fifo(t):
            tar_theme(t, "Fifo/")
            tar_add(t, "Fifo/cursors/p", kind=tarfile.FIFOTYPE)
        ok, err = bad("fifo.tar.gz", fifo)
        check("guard: FIFO rejected", ok, err)

        def big(t):
            tar_theme(t, "Big/")
            tar_add(t, "Big/cursors/big", b"\0" * (33 * 1024 * 1024))
        ok, err = bad("big.tar.gz", big)
        check("guard: file larger than 32 MB rejected", ok, err)

        def many(t):
            tar_theme(t, "Many/")
            for i in range(5100):
                tar_add(t, f"Many/cursors/f{i}", b"")
        ok, err = bad("many.tar.gz", many)
        check("guard: more than 5000 entries rejected", ok, err)

        def deep(t):
            tar_theme(t, "Deep/")
            tar_add(t, "Deep/" + "/".join(["d"] * 14) + "/f", b"x")
        ok, err = bad("deep.tar.gz", deep)
        check("guard: nesting deeper than the limit rejected", ok, err)

        zpath = os.path.join(src, "ztrav.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("ZipEvil/index.theme", "[Icon Theme]\n")
            zf.writestr("ZipEvil/cursors/default", "x")
            zf.writestr("../zip-escape", "x")
        res = env.run("install", zpath)
        check("guard: zip ../ traversal rejected", res.returncode != 0 and installed_names(env) == before and not os.path.exists(os.path.join(env.data, "zip-escape")), res.stderr)

        zpath = os.path.join(src, "zlink.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("ZipLink/index.theme", "[Icon Theme]\n")
            zf.writestr("ZipLink/cursors/default", "x")
            zi = zipfile.ZipInfo("ZipLink/cursors/bad")
            zi.create_system = 3
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "../../../outside")
        res = env.run("install", zpath)
        check("guard: zip symlink escaping the theme rejected", res.returncode != 0 and installed_names(env) == before, res.stderr)

        folder = os.path.join(src, "FolderEsc")
        make_xcursor(folder, symlink=False)
        os.symlink("/etc/passwd", os.path.join(folder, "cursors", "bad"))
        res = env.run("install", folder)
        check("guard: folder with an absolute symlink rejected", res.returncode != 0 and installed_names(env) == before, res.stderr)

        folder = os.path.join(src, "FolderFifo")
        make_xcursor(folder)
        os.mkfifo(os.path.join(folder, "cursors", "pipe"))
        res = env.run("install", folder)
        check("guard: folder with a FIFO rejected", res.returncode != 0 and installed_names(env) == before, res.stderr)

        empty = os.path.join(src, "Empty")
        os.makedirs(empty)
        res = env.run("install", empty)
        check("install: folder without a cursor theme rejected", res.returncode != 0, res.stderr)

        # symlinked icons dir
        env2 = Env()
        try:
            real = os.path.join(env2.home, "real-icons")
            os.makedirs(real)
            os.makedirs(os.path.join(env2.data, "icons"))
            os.rmdir(os.path.join(env2.data, "icons"))
            os.symlink(real, os.path.join(env2.data, "icons"))
            res = env2.run("install", os.path.join(src, "a.tar.gz"))
            check("guard: symlinked ~/.local/share/icons refused", res.returncode != 0 and os.listdir(real) == [], res.stderr)
        finally:
            env2.cleanup()

        env3 = Env()
        try:
            real = os.path.join(env3.tmp, "real-share")
            os.makedirs(real)
            shutil.rmtree(env3.data)
            os.symlink(real, env3.data)
            res = env3.run("install", os.path.join(src, "a.tar.gz"))
            check("guard: symlinked ~/.local/share refused", res.returncode != 0 and os.listdir(real) == [], res.stderr)
        finally:
            env3.cleanup()

        # Regression: a wrapped theme whose symlink stays inside staging but climbs above
        # the theme root, so it would escape ~/.local/share/icons once the theme is moved.
        def wrapped_escape(t):
            tar_theme(t, "wrapper/Evil/")
            tar_add(t, "wrapper/outside-secret", b"secret")
            tar_add(t, "wrapper/Evil/cursors/bad", kind=tarfile.SYMTYPE, link="../../../outside-secret")
        before = installed_names(env)
        ok, err = bad("wrapped-escape.tar.gz", wrapped_escape)
        check("guard: wrapped theme symlink that stays in staging but escapes the theme root rejected (tar)", ok and "Evil" not in installed_names(env), err)

        wfolder = os.path.join(src, "wfolder", "wrapper")
        make_xcursor(os.path.join(wfolder, "Evil"))
        with open(os.path.join(wfolder, "outside-secret"), "w", encoding="utf-8") as fh:
            fh.write("secret")
        os.symlink("../../../outside-secret", os.path.join(wfolder, "Evil", "cursors", "bad"))
        res = env.run("install", os.path.join(src, "wfolder"))
        check("guard: wrapped theme symlink escaping the theme root rejected (folder)", res.returncode != 0 and installed_names(env) == before, res.stderr)

        zpath = os.path.join(src, "wrapped-escape.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("wrapper/Evil/index.theme", "[Icon Theme]\n")
            zf.writestr("wrapper/Evil/cursors/default", "x")
            zf.writestr("wrapper/outside-secret", "secret")
            zi = zipfile.ZipInfo("wrapper/Evil/cursors/bad")
            zi.create_system = 3
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "../../../outside-secret")
        res = env.run("install", zpath)
        check("guard: wrapped theme symlink escaping the theme root rejected (zip)", res.returncode != 0 and installed_names(env) == before, res.stderr)

        # A wrapped theme with an internal relative symlink is still accepted.
        def wrapped_ok(t):
            tar_theme(t, "wrapper/Good/")
        path = os.path.join(src, "wrapped-ok.tar.gz")
        write_tar(path, wrapped_ok)
        res = env.run("install", path)
        link = os.path.join(env.icons, "Good", "cursors", "left_ptr")
        check("install: wrapped theme with an internal relative symlink still installs", res.returncode == 0 and os.path.islink(link), res.stderr)

        # Regression: removal refuses a symlinked parent between $HOME and the theme dir.
        for label, rel in (("~/.local/share", os.path.join(".local", "share")), ("~/.local", ".local")):
            env4 = Env()
            try:
                make_xcursor(os.path.join(env4.data, "icons", "Victim"))
                real = os.path.join(env4.tmp, "moved" + rel.replace(os.sep, "-"))
                source = os.path.join(env4.home, rel)
                shutil.move(source, real)
                os.symlink(real, source)
                victim = os.path.join(real, "icons", "Victim") if rel.endswith("share") else os.path.join(real, "share", "icons", "Victim")
                res = env4.run("remove", "Victim")
                check(f"remove: symlinked {label} refused and the theme kept", res.returncode != 0 and os.path.isdir(victim), res.stderr + " " + victim)
            finally:
                env4.cleanup()

        # ── removal ──
        res = env.run("remove", "Adwaita")
        check("remove: system theme refused", res.returncode != 0 and os.path.isdir(os.path.join(env.system, "Adwaita")), res.stderr)
        res = env.run("remove", "../Adwaita")
        check("remove: path traversal refused", res.returncode != 0)
        res = env.run("remove", "/usr/share/icons/Adwaita")
        check("remove: absolute path refused", res.returncode != 0 and os.path.isdir("/usr/share/icons/Adwaita"))
        outside = os.path.join(env.tmp, "outside-theme")
        make_xcursor(outside)
        os.symlink(outside, os.path.join(env.home, ".icons", "Linked"))
        res = env.run("remove", "Linked")
        check("remove: user symlink removed without touching its target", res.returncode == 0 and not os.path.lexists(os.path.join(env.home, ".icons", "Linked")) and os.path.isdir(outside), res.stderr)
        env.run("set", "theme", "Two")
        res = env.run("remove", "Two")
        check("remove: user theme removed, and the chosen theme falls back to Adwaita", res.returncode == 0 and "Two" not in installed_names(env) and status(env).get("theme") == "Adwaita", res.stderr)
        res = env.run("remove", "Hy")
        check("remove: theme in ~/.icons removed", res.returncode == 0 and not os.path.exists(os.path.join(env.home, ".icons", "Hy")), res.stderr)

        # ── wiring ──
        autostart = open(os.path.join(HYPR_DIR, "autostart.lua"), encoding="utf-8").read()
        check(
            "autostart.lua: cursor.sh apply is the only login cursor writer (no racing Adwaita defaults)",
            "cursor.sh apply" in autostart
            and "gsettings set org.gnome.desktop.interface cursor-theme" not in autostart
            and "gsettings set org.gnome.desktop.interface cursor-size" not in autostart,
        )
        qa_checks(env)
        for mode in ("floating", "tiling"):
            text = open(os.path.join(CORE_DIR, "desktops", mode, "profile.conf"), encoding="utf-8").read()
            check(f"profile ({mode}): cursor.sh and cursor-settings.py are linked", "shared/hypr/cursor.sh:hypr/cursor.sh" in text and "shared/hypr/cursor-settings.py:hypr/cursor-settings.py" in text)
        desktop = open(os.path.join(CORE_DIR, "desktops", "shared", "settings-apps", "demiarch-cursor.desktop"), encoding="utf-8").read()
        check("settings hub: Cursor entry launches cursor.sh", "X-demiArch-Action=cursor.sh" in desktop and "\nName=Cursor\n" in desktop)
        runners = open(os.path.join(TESTS_DIR, "run-all.sh"), encoding="utf-8").read()
        check("run-all.sh: registers test-cursor-settings-516", "test-cursor-settings-516" in runners)

        polish_checks()
        morph_style_checks(env)
        gui_check(env)
    finally:
        env.cleanup()
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


def morph_style_checks(env):
    """#551: morph_style (parametric / blend, default parametric) through cursor.sh, Advanced, and plugins.lua."""
    key = "plugin:demiarch_cursor:morph_style"
    st = status(env)
    res = env.run("status")
    check("#551: status reports the default morph style parametric",
          st.get("morph_style") == "parametric" and "morph-style: parametric" in res.stdout, res.stdout)

    res = env.run("set", "morph-style", "blend")
    lua = env.lua()
    check("#551: set morph-style blend saves plugin:demiarch_cursor:morph_style and writes guarded Lua",
          res.returncode == 0 and env.overrides().get(key) == "blend"
          and 'hl.get_config("plugin.demiarch_cursor.morph_style") ~= nil' in lua and 'morph_style = "blend"' in lua,
          res.stdout + res.stderr + lua)
    if shutil.which("luac"):
        parsed = subprocess.run(["luac", "-p", env.lua_path], capture_output=True, text=True)
        check("#551: generated Lua with morph_style parses", parsed.returncode == 0, parsed.stderr)
    check("#551: status --json shows blend", status(env).get("morph_style") == "blend")

    res = env.run("set", "morph_style", "parametric")
    check("#551: set morph_style (underscore spelling) accepts parametric",
          res.returncode == 0 and env.overrides().get(key) == "parametric", res.stderr)
    res = env.run("set", "morph-style", "Blend")
    check("#551: morph style names are case-insensitive", res.returncode == 0 and env.overrides().get(key) == "blend", res.stderr)
    res = env.run("set", "morph-style", "linear")
    check("#551: set morph-style linear is refused and leaves blend saved",
          res.returncode != 0 and env.overrides().get(key) == "blend" and "parametric or blend" in res.stderr, res.stderr)

    res = env.store_run("set", key, "parametric")
    check("#551: Advanced set morph_style shows in Cursor status", res.returncode == 0 and status(env).get("morph_style") == "parametric", res.stderr)
    env.run("set", "morph-style", "blend")
    res = env.store_run("get", key)
    check("#551: Cursor set morph-style shows in Advanced get", res.stdout.strip() == "blend", res.stdout)
    res = env.store_run("set", key, "wobble")
    check("#551: Advanced refuses a morph_style outside parametric / blend",
          res.returncode != 0 and env.overrides().get(key) == "blend", res.stderr)

    res = env.run("reset", "morph_style")
    check("#551: reset morph_style returns to the default parametric",
          res.returncode == 0 and key not in env.overrides() and status(env).get("morph_style") == "parametric", res.stderr)
    env.run("set", "morph-style", "blend")
    res = env.run("reset", "morph-style")
    check("#551: reset morph-style returns to the default parametric",
          res.returncode == 0 and key not in env.overrides() and status(env).get("morph_style") == "parametric", res.stderr)

    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("hyprland_settings_551", STORE_PY)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    opt = mod.BY_KEY.get(key, {})
    check("#551: Advanced lists morph_style as a cursor plugin option with choices parametric / blend, default parametric",
          opt.get("type") == "string" and opt.get("choices") == ["parametric", "blend"]
          and opt.get("default") == "parametric" and opt.get("plugin") is True and opt.get("category") == "cursor"
          and key in [o["key"] for o in mod.GUI_OPTIONS], json.dumps(opt))
    check("#551: morph_style stays outside the 405-option Hyprland catalog",
          len(mod.OPTIONS) == 405 and all(o["key"] != key for o in mod.OPTIONS))
    plugins_lua = open(os.path.join(HYPR_DIR, "plugins.lua"), encoding="utf-8").read()
    check("#551: shipped plugins.lua default morph_style is parametric", 'morph_style = "parametric",' in plugins_lua)
    main_cpp = open(os.path.join(HYPR_DIR, "plugins", "demiarch-cursor", "src", "main.cpp"), encoding="utf-8").read()
    check("#551: the plugin registers morph_style with default parametric",
          '"plugin:demiarch_cursor:morph_style"' in main_cpp and 'std::string{"parametric"}' in main_cpp)
    morph_style_old_plugin_checks(env)


def morph_style_old_plugin_checks(env):
    # Upgrade: an older demiarch-cursor.so still loaded after an update registers enabled but not morph_style.
    if not shutil.which("lua"):
        return
    user_settings = os.path.join(HYPR_DIR, "user-settings.lua")
    harness = '''
local calls = {}
local known = {}
for _, k in ipairs(arg) do known[k] = true end
hl = {
  config = function(tbl) calls[#calls + 1] = tbl end,
  get_config = function(k) if known[k] then return true end return nil end,
  env = function() end,
}
dofile(os.getenv("USER_SETTINGS_LUA"))
local style, morph = nil, nil
for _, c in ipairs(calls) do
  local cur = c.plugin and c.plugin.demiarch_cursor
  if cur and cur.morph_style ~= nil then style = cur.morph_style end
  if cur and cur.morph_ms ~= nil then morph = cur.morph_ms end
end
print("style=" .. tostring(style) .. " morph_ms=" .. tostring(morph))
'''

    def run_user_settings(*keys):
        run_env = dict(env.env(), USER_SETTINGS_LUA=user_settings)
        res = subprocess.run(["lua", "-", *keys], input=harness, env=run_env, capture_output=True, text=True, timeout=10)
        return res.returncode, res.stdout.strip(), res.stderr.strip()

    env.run("set", "morph-style", "blend")
    env.run("set", "morph", "400")
    lua = env.lua()
    old_lua = lua.replace(
        'hl.get_config("plugin.demiarch_cursor.morph_style") ~= nil',
        'hl.get_config("plugin.demiarch_cursor.enabled") ~= nil',
    )
    check("#551: saved morph_style override is guarded on morph_style itself, not only on enabled",
          'if hl.get_config("plugin.demiarch_cursor.morph_style") ~= nil then' in lua
          and 'if hl.get_config("plugin.demiarch_cursor.enabled") ~= nil then' in lua,
          lua)

    rc, out, err = run_user_settings("plugin.demiarch_cursor.enabled")
    check("#551: generated Lua skips a saved morph_style while an older plugin (enabled, no morph_style) is loaded",
          rc == 0 and out == "style=nil morph_ms=400", out + err)
    rc, out, err = run_user_settings("plugin.demiarch_cursor.enabled", "plugin.demiarch_cursor.morph_style")
    check("#551: generated Lua applies a saved morph_style when the loaded plugin registers it",
          rc == 0 and out == "style=blend morph_ms=400", out + err)

    with open(env.lua_path, "w", encoding="utf-8") as fh:
        fh.write(old_lua)
    rc, out, err = run_user_settings("plugin.demiarch_cursor.enabled")
    check("#551: user-settings.lua drops a morph_style block saved with the older enabled guard while an older plugin is loaded",
          rc == 0 and out == "style=nil morph_ms=400", out + err)
    rc, out, err = run_user_settings("plugin.demiarch_cursor.enabled", "plugin.demiarch_cursor.morph_style")
    check("#551: user-settings.lua keeps a morph_style block saved with the older enabled guard when the plugin registers it",
          rc == 0 and out == "style=blend morph_ms=400", out + err)
    env.run("reset", "morph-style")
    env.run("reset", "morph")


def morph_style_gui_check(win, cards, Gtk):
    """#551: Morph style dropdown sits between Size and Morph duration on the demiarch-cursor card."""
    combos = []

    def walk(widget):
        if isinstance(widget, Gtk.ComboBoxText):
            combos.append(widget)
        if isinstance(widget, Gtk.Container):
            for c in widget.get_children():
                walk(c)

    walk(cards[0] if cards else win)
    items = []
    if len(combos) == 1:
        model = combos[0].get_model()
        items = [row[0] for row in model]
    check("#551: GTK3 window: one Morph style dropdown with Parametric and SDF Blend",
          len(combos) == 1 and items == ["Parametric", "SDF Blend"], f"{len(combos)} combos, {items}")
    if not cards:
        return
    order = []

    def rows(widget):
        if isinstance(widget, Gtk.SpinButton):
            order.append("spin")
        elif isinstance(widget, Gtk.ComboBox):
            order.append("combo")
        elif isinstance(widget, Gtk.Switch):
            order.append("switch")
        if isinstance(widget, Gtk.Container):
            for c in widget.get_children():
                rows(c)

    for child in cards[0].get_children():
        rows(child)
    check("#551: GTK3 window: Morph style dropdown is between the Size and Morph duration spins",
          order == ["switch", "spin", "combo", "spin"], str(order))
    if len(combos) == 1:
        check("#551: GTK3 window: Morph style dropdown shows the saved default Parametric",
              combos[0].get_active_id() == "parametric", str(combos[0].get_active_id()))


def qa_checks(env):
    """Live-QA follow-ups for #516: GTK key cleanup, float class, dark styling, Advanced sync,
    and a single Hyprland reload when removing the chosen theme."""
    # Stale gtk-cursor-size from the earlier build is removed, other keys and sections stay.
    stale = (
        "[Settings]\n"
        "gtk-theme-name=Adwaita-dark\n"
        "gtk-cursor-size=24\n"
        "gtk-cursor-theme-name=Old\n"
        "\n[Other]\n"
        "gtk-cursor-size=99\n"
    )
    for gtk in ("gtk-3.0", "gtk-4.0"):
        d = os.path.join(env.cfg, gtk)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "settings.ini"), "w", encoding="utf-8") as fh:
            fh.write(stale)
    res = env.run("apply")
    texts = []
    for gtk in ("gtk-3.0", "gtk-4.0"):
        with open(os.path.join(env.cfg, gtk, "settings.ini"), encoding="utf-8") as fh:
            texts.append(fh.read())
    settings_sections = [t.split("[Other]")[0] for t in texts]
    check(
        "apply: writes gtk-cursor-theme-size and removes stale gtk-cursor-size from [Settings]",
        res.returncode == 0
        and all("gtk-cursor-theme-size=" in t for t in settings_sections)
        and all("gtk-cursor-size" not in t for t in settings_sections)
        and all("gtk-theme-name=Adwaita-dark" in t for t in texts)
        and all("[Other]\ngtk-cursor-size=99" in t for t in texts),
        repr(texts) + res.stderr,
    )
    src = open(os.path.join(HYPR_DIR, "cursor-settings.py"), encoding="utf-8").read()
    cursor_sh = open(CURSOR_SH, encoding="utf-8").read()
    check("gtk-cursor-size is not written by cursor-settings.py or cursor.sh",
          '"gtk-cursor-size":' not in src and "gtk-cursor-size" not in cursor_sh)

    # Window class: same default as the other settings apps, floated by utilities-float.
    check("Cursor settings uses the default dg.init() class like the other settings apps",
          "\n    dg.init()\n" in src and 'dg.init("demiarch-cursor-settings")' not in src)
    rules = open(os.path.join(HYPR_DIR, "rules.lua"), encoding="utf-8").read()
    util = rules.split('name = "utilities-float"', 1)[1].split("})", 1)[0]
    check("rules.lua: utilities-float floats and centres org.demiarch.float",
          "org.demiarch.float" in util and "float = true" in util and "center = true" in util)

    # Dark styling for lists and spin buttons in the shared settings CSS.
    gtk_src = open(os.path.join(HYPR_DIR, "demiarch_gtk.py"), encoding="utf-8").read()
    check("demiarch_gtk CSS styles settings lists and spin buttons",
          ".demiarch-settings list" in gtk_src and ".demiarch-settings spinbutton" in gtk_src)
    # The CSS template doubles braces, and palette placeholders like {primary} contain braces,
    # so read from the rule's opening brace to its closing "}}".
    start = gtk_src.find(".demiarch-settings list row:selected")
    opened = gtk_src.find("{", start) if start >= 0 else -1
    closed = gtk_src.find("}}", opened) if opened >= 0 else -1
    block = gtk_src[opened:closed] if closed >= 0 else ""
    sel_bg = re.search(r"background-color:\s*([^;]+);", block)
    bg = sel_bg.group(1).strip() if sel_bg else ""
    check("demiarch_gtk CSS keeps a visible highlight on selected list rows",
          bool(bg) and "transparent" not in bg and not re.search(r",\s*0(?:\.0+)?\s*\)\s*$", bg),
          bg or "no row:selected rule")

    # Advanced -> Cursor sync.
    make_xcursor(os.path.join(env.icons, "Adv"))
    gtk3 = os.path.join(env.cfg, "gtk-3.0", "settings.ini")
    envd = os.path.join(env.cfg, "environment.d", "90-demiarch-cursor.conf")

    def gtk3_text():
        return open(gtk3, encoding="utf-8").read() if os.path.exists(gtk3) else ""

    def envd_text():
        return open(envd, encoding="utf-8").read() if os.path.exists(envd) else ""

    res = env.store_run("set", "demiarch:cursor:theme", "Adv")
    check("Advanced set demiarch:cursor:theme re-applies GTK settings.ini and environment.d",
          res.returncode == 0 and "gtk-cursor-theme-name=Adv" in gtk3_text() and "XCURSOR_THEME=Adv" in envd_text(),
          res.stderr + gtk3_text() + envd_text())
    res = env.store_run("set", "demiarch:cursor:theme_size", "40")
    check("Advanced set demiarch:cursor:theme_size re-applies the GTK cursor size",
          res.returncode == 0 and "gtk-cursor-theme-size=40" in gtk3_text() and "XCURSOR_SIZE=40" in envd_text(),
          res.stderr + gtk3_text())
    before_dry = gtk3_text()
    res = env.store_run("reset", "demiarch:cursor:theme", "--dry-run")
    check("Advanced reset demiarch:cursor:theme --dry-run leaves the saved theme and GTK settings alone",
          res.returncode == 0 and env.overrides().get("demiarch:cursor:theme") == "Adv"
          and "gtk-cursor-theme-name=Adv" in gtk3_text() and gtk3_text() == before_dry,
          res.stderr + gtk3_text())
    res = env.store_run("reset", "demiarch:cursor:theme")
    check("Advanced reset demiarch:cursor:theme re-applies the default theme",
          res.returncode == 0 and "gtk-cursor-theme-name=Adwaita" in gtk3_text() and "XCURSOR_THEME=Adwaita" in envd_text(),
          res.stderr + gtk3_text() + envd_text())
    env.store_run("set", "demiarch:cursor:theme", "Adv")
    env.store_run("set", "demiarch:cursor:theme_size", "44")
    res = env.store_run("reset", "--category", "cursor")
    check("Advanced reset --category cursor re-applies the default theme and size",
          res.returncode == 0 and "gtk-cursor-theme-name=Adwaita" in gtk3_text() and "gtk-cursor-theme-size=24" in gtk3_text(),
          res.stderr + gtk3_text())
    env.store_run("set", "demiarch:cursor:theme", "Adv")
    res = env.store_run("reset")
    check("Advanced reset (all) re-applies the default theme",
          res.returncode == 0 and "gtk-cursor-theme-name=Adwaita" in gtk3_text(), res.stderr + gtk3_text())

    # Removing the chosen theme reloads Hyprland once.
    make_xcursor(os.path.join(env.icons, "Gone"))
    env.run("set", "theme", "Gone")
    if os.path.exists(env.log):
        os.remove(env.log)
    res = env.run("remove", "Gone", live=True)
    reloads = env.calls().count("hyprctl reload")
    check("remove: chosen theme falls back and reloads Hyprland once",
          res.returncode == 0 and status(env).get("theme") == "Adwaita" and reloads == 1,
          f"reloads={reloads} " + res.stderr)


def polish_checks():
    """Advanced default Cursor Theme, re-apply on demiarch-cursor toggle, generated theme guard."""
    env = Env()
    try:
        gtk3 = os.path.join(env.cfg, "gtk-3.0", "settings.ini")
        envd = os.path.join(env.cfg, "environment.d", "90-demiarch-cursor.conf")

        def text(path):
            return open(path, encoding="utf-8").read() if os.path.exists(path) else ""

        def adv_get(key):
            return env.store_run("get", key).stdout.strip()

        # 1. Advanced default display for Cursor Theme.
        check("Advanced get demiarch:cursor:theme: Adwaita while the generated theme is not installed",
              adv_get("demiarch:cursor:theme") == "Adwaita", adv_get("demiarch:cursor:theme"))
        make_xcursor(os.path.join(env.icons, "demiarch"))
        got = adv_get("demiarch:cursor:theme")
        check("Advanced get demiarch:cursor:theme: demiarch when it is the active default",
              got == "demiarch", got)
        rd = subprocess.run(
            ["python3", "-c",
             "import importlib.machinery, importlib.util, json; "
             "l = importlib.machinery.SourceFileLoader('hs', " + json.dumps(STORE_PY) + "); "
             "s = importlib.util.spec_from_loader(l.name, l); m = importlib.util.module_from_spec(s); "
             "l.exec_module(m); print(json.dumps(m.read_setting('demiarch:cursor:theme')))"],
            env=env.env(), capture_output=True, text=True, timeout=60)
        rd_val = json.loads(rd.stdout).get("value") if rd.returncode == 0 else rd.stderr
        check("Advanced read_setting demiarch:cursor:theme: demiarch when it is the active default",
              rd_val == "demiarch", str(rd_val))
        check("Advanced get agrees with cursor.sh status",
              status(env).get("theme") == "demiarch", json.dumps(status(env)))
        env.store_run("set", "plugin:demiarch_cursor:enabled", "false")
        got = adv_get("demiarch:cursor:theme")
        check("Advanced get demiarch:cursor:theme: Adwaita after demiarch-cursor is turned off",
              got == "Adwaita", got)
        env.store_run("reset", "plugin:demiarch_cursor:enabled")
        got = adv_get("demiarch:cursor:theme")
        check("Advanced get demiarch:cursor:theme: demiarch again after demiarch-cursor is reset",
              got == "demiarch", got)
        make_xcursor(os.path.join(env.icons, "Adv"))
        env.store_run("set", "demiarch:cursor:theme", "Adv")
        got = adv_get("demiarch:cursor:theme")
        check("Advanced get demiarch:cursor:theme: a chosen theme is shown as chosen",
              got == "Adv", got)
        env.store_run("reset", "demiarch:cursor:theme")

        # 2. Re-apply when plugin:demiarch_cursor:enabled changes in Advanced.
        env.run("apply")
        check("setup: apply writes demiarch while demiarch-cursor is on",
              "gtk-cursor-theme-name=demiarch" in text(gtk3), text(gtk3))
        res = env.store_run("set", "plugin:demiarch_cursor:enabled", "false")
        check("Advanced set plugin:demiarch_cursor:enabled off re-applies the theme (Adwaita)",
              res.returncode == 0 and "gtk-cursor-theme-name=Adwaita" in text(gtk3)
              and "XCURSOR_THEME=Adwaita" in text(envd),
              res.stderr + text(gtk3) + text(envd))
        res = env.store_run("reset", "plugin:demiarch_cursor:enabled")
        check("Advanced reset plugin:demiarch_cursor:enabled re-applies the theme (demiarch)",
              res.returncode == 0 and "gtk-cursor-theme-name=demiarch" in text(gtk3)
              and "XCURSOR_THEME=demiarch" in text(envd),
              res.stderr + text(gtk3) + text(envd))
        env.store_run("set", "plugin:demiarch_cursor:enabled", "false")
        before = text(gtk3)
        res = env.store_run("reset", "plugin:demiarch_cursor:enabled", "--dry-run")
        check("Advanced reset plugin:demiarch_cursor:enabled --dry-run leaves GTK settings alone",
              res.returncode == 0 and text(gtk3) == before
              and env.overrides().get("plugin:demiarch_cursor:enabled") is False,
              res.stderr + text(gtk3))
        env.store_run("reset", "plugin:demiarch_cursor:enabled")

        # 3. The generated demiarch theme cannot be removed.
        theme_dir = os.path.join(env.icons, "demiarch")
        res = env.run("remove", "demiarch")
        check("remove: the generated demiarch theme is refused and kept",
              res.returncode != 0 and os.path.isdir(theme_dir)
              and "generated" in res.stderr and "cannot be removed" in res.stderr,
              res.stderr)
        listed = names(env).get("demiarch", {})
        check("list: the generated demiarch theme is still listed as a user theme",
              listed.get("scope") == "user", json.dumps(listed))
    finally:
        env.cleanup()


def advanced_gui_check(env, Gtk):
    """Advanced window shows the effective default Cursor Theme and follows the toggle."""
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("hyprland_settings_polish", STORE_PY)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    ctrl, Gtk = mod.create_window()

    def pump():
        while Gtk.events_pending():
            Gtk.main_iteration()

    def count_widgets(widget):
        n = 1
        if isinstance(widget, Gtk.Container):
            for c in widget.get_children():
                n += count_widgets(c)
        return n

    def theme_text():
        found = []

        def walk(widget):
            if isinstance(widget, Gtk.Entry):
                found.append(widget)
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    walk(c)

        # The Cursor Theme row is the box holding the "demiarch:cursor:theme" key label.
        rows = []

        def find_rows(widget):
            if isinstance(widget, Gtk.Box):
                labels = []

                def labs(w):
                    if isinstance(w, Gtk.Label):
                        labels.append(w.get_text())
                    if isinstance(w, Gtk.Container):
                        for c in w.get_children():
                            labs(c)

                labs(widget)
                if "demiarch:cursor:theme" in labels:
                    rows.append(widget)
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    find_rows(c)

        find_rows(ctrl.opt_box)
        if not rows:
            return None
        for row in sorted(rows, key=count_widgets):
            found = []
            walk(row)
            if found:
                return found[0].get_text()
        return None

    def switch_for_enabled():
        rows = []

        def find_rows(widget):
            if isinstance(widget, Gtk.Box):
                labels = []

                def labs(w):
                    if isinstance(w, Gtk.Label):
                        labels.append(w.get_text())
                    if isinstance(w, Gtk.Container):
                        for c in w.get_children():
                            labs(c)

                labs(widget)
                if "plugin:demiarch_cursor:enabled" in labels:
                    rows.append(widget)
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    find_rows(c)

        find_rows(ctrl.opt_box)
        found = []

        def walk(widget):
            if isinstance(widget, Gtk.Switch):
                found.append(widget)
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    walk(c)

        for row in sorted(rows, key=count_widgets):
            found = []
            walk(row)
            if found:
                return found[0]
        return None

    try:
        pump()
        ctrl.cat_list.select_row(ctrl.cat_rows["cursor"])
        pump()
        shown = theme_text()
        check("Advanced window: Cursor Theme shows demiarch when it is the active default",
              shown == "demiarch", str(shown))
        sw = switch_for_enabled()
        check("Advanced window: Cursor Plugin Enabled switch is present", sw is not None)
        if sw is not None:
            sw.set_active(False)
            pump()
            shown = theme_text()
            check("Advanced window: Cursor Theme shows Adwaita after demiarch-cursor is switched off",
                  shown == "Adwaita" and env.overrides().get("plugin:demiarch_cursor:enabled") is False,
                  str(shown) + " " + json.dumps(env.overrides()))
            ctrl.reset_option("plugin:demiarch_cursor:enabled")
            pump()
            shown = theme_text()
            check("Advanced window: Cursor Theme shows demiarch again after demiarch-cursor is reset",
                  shown == "demiarch", str(shown))
    finally:
        ctrl.win.destroy()


def _kind(widget, Gtk):
    if isinstance(widget, Gtk.Switch):
        return "switch"
    if isinstance(widget, Gtk.SpinButton):
        return "spin"
    if isinstance(widget, Gtk.RadioButton):
        return "radio"
    if isinstance(widget, Gtk.CheckButton):
        return "check"
    if isinstance(widget, Gtk.ComboBox):
        return "combo"
    if isinstance(widget, Gtk.Button):
        return "button"
    return None


def _edge_controls(card, Gtk):
    """Controls on the first and last content rows of a card (skipping headings)."""
    children = card.get_children()
    rows = [c for c in children if not isinstance(c, Gtk.Label)]

    def kinds(widget):
        found = []
        parent = widget.get_parent()
        if type(parent).__name__ == "ResetSlot" and (
                widget is parent.placeholder or not widget.get_visible()):
            return found
        k = _kind(widget, Gtk)
        if k:
            found.append(k)
        if isinstance(widget, Gtk.Container):
            for c in widget.get_children():
                found.extend(kinds(c))
        return found

    if not rows:
        return [], []
    return kinds(rows[0]), kinds(rows[-1])


def trails_gui_check(env, cards, Gtk):
    """#568: Cursor trails card uses the same saved settings as the CLI."""
    import json
    import subprocess
    import time
    import cursor_trails as ct

    if len(cards) != 5:
        check("#568: GTK3 window: cursor trails card is last", False, str(len(cards)))
        return
    card = cards[-1]
    widgets = []

    def walk(widget):
        widgets.append(widget)
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                walk(child)

    walk(card)
    switches = [w for w in widgets if isinstance(w, Gtk.Switch)]
    combos = [w for w in widgets if isinstance(w, Gtk.ComboBoxText)]
    sliders = [w for w in widgets if isinstance(w, Gtk.Scale)]
    previews = [w for w in widgets if isinstance(w, Gtk.DrawingArea)]
    labels = [w for w in widgets if isinstance(w, Gtk.Label)]
    check("#568: GTK3 window: cursor trails starts with a switch and ends with a preview",
          bool(switches) and bool(previews) and card.get_children()[-1] is previews[-1]
          and [w for w in widgets if isinstance(w, (Gtk.Switch, Gtk.ComboBox, Gtk.Scale))][0] is switches[0]
          and len(combos) == 1 and len(sliders) == 3)
    if not (switches and combos and len(sliders) == 3 and previews):
        return

    keys = ("XDG_STATE_HOME", "XDG_RUNTIME_DIR", "HYPRLAND_INSTANCE_SIGNATURE")
    old = {key: os.environ.get(key) for key in keys}
    os.environ["XDG_STATE_HOME"] = os.path.join(env.home, ".local", "state")
    os.environ.pop("XDG_RUNTIME_DIR", None)
    os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
    locations = ct.paths()

    def pump(seconds=0):
        end = time.monotonic() + seconds
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration()
            if time.monotonic() >= end:
                break
            time.sleep(0.02)

    def cli(*args):
        environment = dict(os.environ)
        result = subprocess.run(
            [sys.executable, "-B", os.path.join(HYPR_DIR, "cursor_trails.py"), *args],
            env=environment, capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise AssertionError((args, result.stdout, result.stderr))
        return result.stdout

    def saved():
        with open(locations["settings"], encoding="utf-8") as fh:
            return json.load(fh)

    switch = switches[0]
    combo = combos[0]
    size, amount, fade = sliders
    reduced = locations["reduced_effects"]
    user = os.path.join(locations["user"], "mine.json")
    try:
        check("#568: GTK3 window: cursor trails are off by default and write nothing",
              not switch.get_active() and combo.get_active_id() == "builtin:ribbon"
              and size.get_value() == 9 and amount.get_value() == 360 and fade.get_value() == 330
              and not os.path.exists(locations["settings"]))
        switch.set_active(True)
        pump()
        check("#568: GTK3 window: cursor trails switch turns trails on", saved()["enabled"])
        trail_rows = [w for w in card.get_children()
                      if str(getattr(w, "demiarch_row_id", "")).startswith("trails-")]
        by_id = {w.demiarch_row_id: w for w in trail_rows}
        enabled_row = by_id["trails-enabled"]
        check("#743: GTK3 window: cursor trails use shared Reset slots and accent bars",
              len(trail_rows) == 5
              and type(card).__name__ == "SettingsCard"
              and all(type(w.reset_slot).__name__ == "ResetSlot"
                      and type(w.modified_indicator).__name__ == "ModifiedIndicator"
                      and w.modified_indicator.get_parent() is card for w in trail_rows)
              and enabled_row.modified_indicator.get_visible()
              and enabled_row.reset_button.get_visible()
              and not any(isinstance(w, Gtk.Label) and w.get_text() == "Modified" for w in labels))
        enabled_row.reset_button.clicked()
        pump()
        check("#743: GTK3 window: cursor trails Reset restores the shipped default",
              saved()["enabled"] is False and saved()["preset"] == "builtin:ribbon"
              and not switch.get_active()
              and not any(w.modified_indicator.get_visible() or w.reset_button.get_visible()
                          for w in trail_rows), str(saved()))
        size.set_value(12)
        pump(0.3)
        check("#743: GTK3 window: a changed cursor trail size marks its row",
              by_id["trails-size"].modified_indicator.get_visible()
              and by_id["trails-size"].reset_button.get_visible())
        size.set_value(9)
        pump(0.3)
        check("#743: GTK3 window: cursor trail size equal to default is not modified",
              not any(w.modified_indicator.get_visible() for w in trail_rows), str(saved()))
        switch.set_active(True)
        pump()
        size.set_value(12)
        amount.set_value(180)
        fade.set_value(900)
        pump(0.3)
        check("#568: GTK3 window: cursor trail sliders save size, length and fade",
              saved()["overrides"] == {"size": 12, "amount": 180, "fade": 900}, str(saved()))

        os.makedirs(locations["user"], exist_ok=True)
        with open(user, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "name": "My Dots", "mode": "particles"}, fh)
        cli("set", "builtin:particles")
        cli("off")
        pump(1.2)
        seen_external = combo.get_active_id() == "builtin:particles"
        combo.set_active_id("user:mine")
        selected_user = saved()["preset"] == "user:mine"
        check("#568: GTK3 window: cursor trails follow CLI changes and offer user presets",
              not switch.get_active() and seen_external and selected_user
              and amount.get_adjustment().get_upper() == 100
              and "amount" not in saved()["overrides"], str(saved()))
        amount.set_value(15)
        pump(0.3)
        check("#568: GTK3 window: particle density saves through the slider",
              saved()["overrides"].get("amount") == 15, str(saved()))

        cli("on")
        with open(reduced, "w", encoding="utf-8") as fh:
            json.dump({"enabled": True}, fh)
        pump(1.2)
        check("#568: GTK3 window: paused cursor trails show the reason",
              switch.get_active() and any(w.get_visible() and "Reduced Effects" in w.get_text()
                                          for w in labels),
              str([w.get_text() for w in labels]))
        os.unlink(reduced)

        try:
            import cairo
        except ImportError:
            print("skip  cursor trail preview drawing: cairo is not available")
        else:
            drawn = []
            for preset in ("builtin:ribbon", "builtin:particles", "builtin:tether"):
                combo.set_active_id(preset)
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32,
                                             max(1, previews[0].get_allocated_width()),
                                             max(1, previews[0].get_allocated_height()))
                previews[0].draw(cairo.Context(surface))
                surface.flush()
                drawn.append(bytes(surface.get_data()))
            check("#568: GTK3 window: preview draws each cursor trail style",
                  len(set(drawn)) == 3 and all(any(data) for data in drawn))
    finally:
        for path in (reduced, user, locations["settings"], locations["log"]):
            if os.path.lexists(path):
                os.unlink(path)
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def gui_check(env):
    if not os.environ.get("DISPLAY"):
        check("GTK3 window: skipped (no DISPLAY; run under xvfb-run)", False)
        return
    make_xcursor(os.path.join(env.data, "icons", "GuiTheme"))
    make_xcursor(os.path.join(env.data, "icons", "demiarch"))
    old = {k: os.environ.get(k) for k in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_DATA_DIRS")}
    os.environ.update({k: v for k, v in env.env().items() if k in old})
    try:
        import importlib.machinery
        import importlib.util

        sys.path.insert(0, HYPR_DIR)
        loader = importlib.machinery.SourceFileLoader("cursor_settings_516", os.path.join(HYPR_DIR, "cursor-settings.py"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        import demiarch_gtk as dg
        from gi.repository import GLib

        dg.init("demiarch-cursor-settings-test")
        from gi.repository import Gtk

        Gtk.main = lambda: None
        mod.run_gui()
        while Gtk.events_pending():
            Gtk.main_iteration()
        windows = [w for w in Gtk.Window.list_toplevels() if isinstance(w, dg.SettingsWindow)]
        check("GTK3 window: Cursor settings window opens", len(windows) == 1, str(len(windows)))
        if not windows:
            return
        win = windows[0]
        check("GTK3 window: title is Cursor", win.get_title() == "Cursor", str(win.get_title()))
        check("GTK3 window: app id / WM_CLASS is org.demiarch.float", GLib.get_prgname() == "org.demiarch.float", str(GLib.get_prgname()))
        lists, spin_widgets = [], []

        def find_lists(widget):
            if isinstance(widget, Gtk.ListBox):
                lists.append(widget)
            if isinstance(widget, Gtk.SpinButton):
                spin_widgets.append(widget)
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    find_lists(c)

        find_lists(win)
        dark = all(
            w.get_style_context().get_background_color(Gtk.StateFlags.NORMAL).alpha == 0
            or w.get_style_context().get_background_color(Gtk.StateFlags.NORMAL).red < 0.3
            for w in lists
        )
        spin_dark = all(w.get_style_context().get_background_color(Gtk.StateFlags.NORMAL).red < 0.3 for w in spin_widgets)
        check("GTK3 window: theme list and spin buttons have a dark background", bool(lists) and dark and spin_dark,
              str([(type(w).__name__, w.get_style_context().get_background_color(Gtk.StateFlags.NORMAL).to_string()) for w in lists + spin_widgets]))
        cards = []
        switches = []
        spins = []
        radios = []

        def walk(widget):
            if isinstance(widget, Gtk.Switch):
                switches.append(widget)
            if isinstance(widget, Gtk.SpinButton):
                spins.append(widget)
            if isinstance(widget, Gtk.RadioButton):
                radios.append(widget)
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    if "demiarch-card" in c.get_style_context().list_classes():
                        cards.append(c)
                    walk(c)

        walk(win)
        check("GTK3 window: five cards (demiarch-cursor, cursor theme, import, demiarch-cursor packs, cursor trails)", len(cards) == 5, str(len(cards)))
        check("GTK3 window: two switches (demiarch-cursor, cursor trails) and three spins (size, morph, theme size)", len(switches) == 2 and len(spins) == 3, f"{len(switches)} switches, {len(spins)} spins")
        check("GTK3 window: morph duration spin shows the saved default 330", any(s.get_value_as_int() == 330 for s in spins))
        labels = sorted(r.get_label() for r in radios)
        check("GTK3 window: theme list shows installed themes", "Adwaita" in labels and "GuiTheme" in labels, str(labels))
        ok = True
        detail = []
        for a, b in zip(cards, cards[1:]):
            _, bottom = _edge_controls(a, Gtk)
            top, _ = _edge_controls(b, Gtk)
            detail.append((bottom, top))
            if set(bottom) & set(top):
                ok = False
        check("UI proximity: no identical controls at adjacent edges of neighboring cards", ok and len(cards) == 5, str(detail))
        morph_style_gui_check(win, cards, Gtk)

        # The generated demiarch theme has no Remove button; other user themes keep theirs.
        rows = {}

        def theme_rows(widget):
            if isinstance(widget, Gtk.ListBoxRow):
                radios_in, buttons_in = [], []

                def inner(w):
                    if isinstance(w, Gtk.RadioButton):
                        radios_in.append(w.get_label())
                    if isinstance(w, Gtk.Button) and not isinstance(w, Gtk.RadioButton) and w.get_label() == "Remove":
                        buttons_in.append(w)
                    if isinstance(w, Gtk.Container):
                        for c in w.get_children():
                            inner(c)

                inner(widget)
                if len(radios_in) == 1:
                    rows[radios_in[0]] = len(buttons_in)
                return
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    theme_rows(c)

        theme_rows(win)
        check("GTK3 window: the generated demiarch theme shows no Remove button",
              rows.get("demiarch") == 0, str(rows))
        check("GTK3 window: other user themes still show Remove, system Adwaita does not",
              rows.get("GuiTheme") == 1 and rows.get("Adwaita") == 0, str(rows))
        cards = []

        def walk_cards(widget):
            if isinstance(widget, Gtk.Container):
                for c in widget.get_children():
                    if "demiarch-card" in c.get_style_context().list_classes():
                        cards.append(c)
                    walk_cards(c)

        walk_cards(win)
        ok = len(cards) == 5
        detail = []
        for a, b in zip(cards, cards[1:]):
            _, bottom = _edge_controls(a, Gtk)
            top, _ = _edge_controls(b, Gtk)
            detail.append((bottom, top))
            if set(bottom) & set(top):
                ok = False
        check("UI proximity: still holds with the generated demiarch theme listed", ok, str(detail))
        trails_gui_check(env, cards, Gtk)
        advanced_gui_check(env, Gtk)

        # Changing the switch writes the shared store.
        if switches:
            switches[0].set_active(False)
            while Gtk.events_pending():
                Gtk.main_iteration()
            check("GTK3 window: turning demiarch-cursor off saves it in hyprland-settings.json", env.overrides().get("plugin:demiarch_cursor:enabled") is False, json.dumps(env.overrides()))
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
