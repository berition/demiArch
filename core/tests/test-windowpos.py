#!/usr/bin/env python3
"""Checks windowpos.py (the floating desktop's window placement): the placement rules, and one
run of the daemon against a fake Hyprland (an event socket and a hyprctl that reads files).
No Hyprland needed:  core/tests/test-windowpos.py"""
import importlib.util
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
script = os.path.join(here, "..", "desktops", "shared", "hypr", "windowpos.py")
spec = importlib.util.spec_from_file_location("windowpos", script)
wp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wp)
sys.dont_write_bytecode = True

MON = [{"id": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1, "transform": 0, "reserved": [0, 0, 0, 40]}]


def win(addr, cls, x, y, w=800, h=600, **kw):
    c = {"address": addr, "mapped": True, "hidden": False, "floating": True, "fullscreen": 0, "pinned": False,
         "class": cls, "title": cls, "at": [x, y], "size": [w, h], "monitor": 0, "tags": [],
         "workspace": {"id": 1, "name": "1"}}
    c.update(kw)
    return c


def rules():
    assert not wp.never_placed(win("0x1", "foo", 0, 0))
    for bad in (win("0x1", "xdg-desktop-portal-gtk", 0, 0), win("0x1", "foo", 0, 0, tags=["dialog"]),
                win("0x1", "steam_app_730", 0, 0), win("0x1", "foo", 0, 0, title="Picture-in-Picture"),
                win("0x1", "foo", 0, 0, w=100, h=50), win("0x1", "", 0, 0),
                # Untitled menus (Steam drop-downs and others) and windows tagged "no-place".
                win("0x1", "steam", 0, 0, title=""), win("0x1", "other-app", 0, 0, title=""),
                win("0x1", "other-app", 0, 0, title="Menu", tags=["no-place"]),
                win("0x1", "other-app", 0, 0, title="Menu", tags=["no-place*"])):
        assert wp.never_placed(bad), bad
    # A titled window of the same app is still placed.
    assert not wp.never_placed(win("0x1", "steam", 0, 0, title="Steam"))
    assert wp.placeable_now(win("0x1", "foo", 0, 0))
    for bad in (win("0x1", "foo", 0, 0, floating=False), win("0x1", "foo", 0, 0, fullscreen=2),
                win("0x1", "foo", 0, 0, pinned=True), win("0x1", "foo", 0, 0, workspace={"id": -98, "name": "special:minimized"})):
        assert not wp.placeable_now(bad), bad


def placement():
    new = win("0x9", "foo", 560, 240)
    # A saved spot that is on the screen is used, with its size.
    saved = {"foo": {"x": 100, "y": 80, "w": 700, "h": 500}}
    assert wp.place(new, [], MON, saved, None) == (100, 80, 700, 500, True)
    # Off the screen (the monitor is gone or smaller): ignored; no earlier window, so it stays put.
    saved = {"foo": {"x": 3000, "y": 80, "w": 700, "h": 500}}
    assert wp.place(new, [], MON, saved, None) is None
    # Under the bar (reserved 40px at the bottom) does not fit either.
    saved = {"foo": {"x": 100, "y": 600, "w": 700, "h": 460}}
    assert wp.place(new, [], MON, saved, None) is None
    # No saved spot: 32px right and down from the last window.
    assert wp.place(new, [], MON, {}, (100, 100)) == (132, 132, 800, 600, False)
    # Running off the screen wraps to the top-left of the work area.
    assert wp.place(new, [], MON, {}, (1100, 100)) == (0, 0, 800, 600, False)
    assert wp.place(new, [], MON, {}, (100, 420)) == (0, 0, 800, 600, False)
    # The saved spot has a window on it already: cascade from there.
    saved = {"foo": {"x": 100, "y": 80, "w": 700, "h": 500}}
    assert wp.place(new, [win("0x2", "foo", 100, 80)], MON, saved, None) == (132, 112, 700, 500, True)
    # A cascade step that lands on a window goes one more.
    assert wp.place(new, [win("0x2", "bar", 132, 132)], MON, {}, (100, 100)) == (164, 164, 800, 600, False)
    # A second monitor to the right counts, and a scaled one is measured in layout units.
    two = MON + [{"id": 1, "x": 1920, "y": 0, "width": 3840, "height": 2160, "scale": 2, "transform": 0}]
    saved = {"foo": {"x": 2000, "y": 50, "w": 700, "h": 500}}
    assert wp.place(new, [], two, saved, None) == (2000, 50, 700, 500, True)


def daemon():
    tmp = tempfile.mkdtemp()
    rt, st, bindir = (os.path.join(tmp, d) for d in ("run", "state", "bin"))
    sigdir = os.path.join(rt, "hypr", "sig")
    for d in (sigdir, st, bindir):
        os.makedirs(d)
    clients_file, log = os.path.join(tmp, "clients.json"), os.path.join(tmp, "dispatch.log")
    json.dump(MON, open(os.path.join(tmp, "monitors.json"), "w"))

    def set_clients(*cs):
        json.dump(list(cs), open(clients_file, "w"))
    hyprctl = os.path.join(bindir, "hyprctl")
    open(hyprctl, "w").write(
        '#!/bin/bash\nd=%s\n[[ $1 == -j ]] && { cat "$d/$2.json"; exit; }\n'
        '[[ $1 == dispatch ]] && echo "$2" >> "$d/dispatch.log"\n' % tmp)
    os.chmod(hyprctl, os.stat(hyprctl).st_mode | stat.S_IXUSR)
    open(log, "w").close()

    srv = socket.socket(socket.AF_UNIX)
    srv.bind(os.path.join(sigdir, ".socket2.sock"))
    srv.listen(1)
    env = dict(os.environ, XDG_RUNTIME_DIR=rt, XDG_STATE_HOME=st, HYPRLAND_INSTANCE_SIGNATURE="sig",
               PATH=bindir + os.pathsep + os.environ["PATH"], PYTHONDONTWRITEBYTECODE="1")
    set_clients(win("0xa", "foo", 100, 80, 700, 500))
    proc = subprocess.Popen([sys.executable, script], env=env)
    try:
        conn, _ = srv.accept()
        second = subprocess.run([sys.executable, script], env=env, timeout=10)   # single instance
        assert second.returncode == 0

        def event(line, wait=0.6):
            conn.sendall((line + "\n").encode())
            time.sleep(wait)

        time.sleep(0.5)
        # The window closes: its place is saved for its app.
        set_clients()
        event("closewindow>>a")
        saved = json.load(open(os.path.join(st, "demiarch", "window-positions.json")))
        assert saved == {"foo": {"x": 100, "y": 80, "w": 700, "h": 500}}, saved
        # The app opens again (the rules centred it): it goes back and gets its size.
        set_clients(win("0xb", "foo", 560, 240))
        event("openwindow>>b,1,foo,foo")
        lines = open(log).read().splitlines()
        assert lines == ["hl.dsp.window.resize({ x = 700, y = 500, window = 'address:0xb' })",
                         "hl.dsp.window.move({ x = 100, y = 80, window = 'address:0xb' })"], lines
        # Another app with no saved spot cascades from it.
        open(log, "w").close()
        set_clients(win("0xb", "foo", 100, 80, 700, 500), win("0xc", "bar", 560, 240))
        event("openwindow>>c,1,bar,bar")
        lines = open(log).read().splitlines()
        assert lines == ["hl.dsp.window.move({ x = 132, y = 112, window = 'address:0xc' })"], lines
        # A dialog is left alone.
        open(log, "w").close()
        set_clients(win("0xb", "foo", 100, 80, 700, 500), win("0xd", "baz", 560, 240, tags=["dialog"]))
        event("openwindow>>d,1,baz,baz")
        assert open(log).read() == ""
    finally:
        proc.terminate()
        proc.wait(timeout=10)


for name, fn in (("placement rules pick the right windows", rules), ("saved spots and cascading", placement),
                 ("the daemon saves on close and restores on open", daemon)):
    fn()
    print("ok  ", name)
