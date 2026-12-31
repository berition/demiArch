#!/usr/bin/env python3
"""Combined Settings window, part 1 of 7 (demiArch #661): the category map, the window
shell, the EmbeddedSettingsPage adapter, and the embedded Notifications and Bar pages.
Part 2 embeds Keyboard, Cursor, Windows, Wallpaper, Screensaver, Login Screen and Startup;
part 3 embeds Sound, Network, Bluetooth and Apps.
No Hyprland. The window checks run under Xvfb when it is available.

  core/tests/test-settings-window-661.py
"""
import importlib.machinery
import json
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HYPR = os.path.join(REPO, "desktops", "shared", "hypr")
REGISTRY = os.path.join(REPO, "desktops", "shared", "settings-apps")
SETTINGS = os.path.join(HYPR, "settings.sh")
WINDOW = os.path.join(HYPR, "settings-window.py")


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def registered_ids():
    ids = []
    for name in sorted(os.listdir(REGISTRY)):
        if name.startswith("demiarch-") and name.endswith(".desktop"):
            ids.append(name[len("demiarch-"):-len(".desktop")])
    return ids


def isolated_env(tmp):
    env = os.environ.copy()
    for name, sub in (
        ("HOME", ""),
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_STATE_HOME", ".local/state"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_CACHE_HOME", ".cache"),
        ("XDG_RUNTIME_DIR", "run"),
    ):
        path = os.path.join(tmp, sub) if sub else tmp
        os.makedirs(path, mode=0o700, exist_ok=True)
        env[name] = path
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir, exist_ok=True)
    hyprctl = os.path.join(bindir, "hyprctl")
    with open(hyprctl, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/env bash\nexit 0\n")
    os.chmod(hyprctl, 0o755)
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GDK_BACKEND"] = "x11"
    for name in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DEMIARCH_ROFI_ANCHOR"):
        env.pop(name, None)
    return env


class SettingsMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load("settings_window_661", "settings-window.py")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-661-")
        self.env = isolated_env(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_every_registered_id_is_on_exactly_one_page(self):
        placed = [i for _c, (_p, _t, ids, _s) in self.mod.pages() for i in ids]
        self.assertEqual(sorted(placed), sorted(set(placed)), "an ID is on two pages")
        self.assertEqual(sorted(placed), registered_ids())
        listed = subprocess.run(["bash", SETTINGS, "list"], env=self.env, capture_output=True,
                                text=True, check=True).stdout
        self.assertEqual(sorted(line.split("\t")[0] for line in listed.splitlines()), registered_ids())

    def test_sidebar_categories_and_pages_in_order(self):
        self.assertEqual([c for c, _ in self.mod.CATEGORIES], [
            "Appearance", "Displays & Windows", "Input", "Sound & Connections", "Apps & System"])
        order = [p for _c, (p, _t, _i, _s) in self.mod.pages()]
        self.assertEqual(order, [
            "wallpaper", "bar", "datetime", "effects", "notifications", "displays", "windows", "keyboard",
            "shortcuts", "cursor", "sound", "network", "bluetooth", "apps", "startup",
            "screensaver", "login", "updates", "system"])
        self.assertEqual(self.mod.page_for_id("hyprland"), "windows")
        self.assertEqual(self.mod.page_for_id("display-settings"), "displays")
        self.assertEqual(self.mod.page_for_id("assistant"), "apps")
        self.assertIsNone(self.mod.page_for_id("nope"))

    def test_every_hyprland_schema_category_is_on_one_page(self):
        import json
        with open(os.path.join(HYPR, "hyprland-settings-schema.json"), encoding="utf-8") as fh:
            schema = json.load(fh)["categories"]
        placed = [s for _c, (_p, _t, _i, cats) in self.mod.pages() for s in cats]
        self.assertEqual(sorted(placed), sorted(schema))

    def test_list_output_is_unchanged_and_window_rejects_unknown_ids(self):
        before = subprocess.run(["bash", SETTINGS, "list"], env=self.env, capture_output=True,
                                text=True, check=True).stdout
        self.assertEqual(len(before.splitlines()), 18)
        bad = subprocess.run(["bash", SETTINGS, "window", "nope"], env=self.env,
                             capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("no settings page called nope", bad.stderr)
        after = subprocess.run(["bash", SETTINGS, "list"], env=self.env, capture_output=True,
                               text=True, check=True).stdout
        self.assertEqual(before, after)
        launch = subprocess.run(["bash", SETTINGS, "launch", "nope"], env=self.env,
                                capture_output=True, text=True)
        self.assertNotEqual(launch.returncode, 0)

    def test_channel_name_opens_the_updates_page(self):
        self.assertEqual(self.mod.page_for_id("channel"), "updates")
        self.assertEqual(self.mod.page_for_id("update"), "updates")
        self.assertEqual(self.mod.page_for_id("display-settings"), "displays")

    def test_both_profiles_link_the_new_window(self):
        for mode in ("floating", "tiling"):
            with open(os.path.join(REPO, "desktops", mode, "profile.conf"), encoding="utf-8") as fh:
                self.assertIn("shared/hypr/settings-window.py:hypr/settings-window.py", fh.read())


GUI_CHILD = r'''
import importlib.machinery, importlib.util, os, sys, time, socket, subprocess
HYPR = sys.argv[1]
sys.path.insert(0, HYPR)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango
import demiarch_gtk as dg

def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

def toplevels():
    return [w for w in Gtk.Window.list_toplevels() if w.get_visible()]

def walk(widget, out):
    out.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            walk(child, out)
    return out

def inside(widget, ancestor):
    while widget is not None and ancestor is not None:
        if widget is ancestor:
            return True
        widget = widget.get_parent()
    return False

def pump(seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

dg.init()
sw = load("settings_window_661", "settings-window.py")
shell = sw.SettingsShell(dg, Gtk, GLib)
shell.win.show_all()
pump()

# One toplevel, fixed sidebar order, no sort control.
assert len(toplevels()) == 1, toplevels()
labels = []
for row in shell.sidebar.get_children():
    labels.append(row.get_child().get_text())
assert labels == ["Appearance", "Wallpaper & Theme", "Bar", "Date & Time", "Effects", "Notifications",
    "Displays & Windows", "Displays", "Windows", "Input", "Keyboard & Mouse", "Shortcuts",
    "Cursor", "Sound & Connections", "Sound", "Network", "Bluetooth", "Apps & System", "Apps",
    "Startup", "Screensaver", "Login Screen", "Updates", "System"], labels
widgets = walk(shell.win, [])
# The wallpaper page's own "Move" menus are not sort controls.
menus = [w.get_label() for w in widgets if isinstance(w, Gtk.MenuButton)]
assert all(m in ("Move to Folder", "Move") for m in menus), menus
texts = [w.get_label() for w in widgets if isinstance(w, Gtk.Button)]
assert not any(t and ("sort" in t.lower() or t in ("Alphabetical", "Most used", "Most recent")) for t in texts), texts
# Besides the global search at the top of the sidebar (part 6), Wallpaper has a local filter.
assert not any(isinstance(w, Gtk.SearchEntry) for w in widgets if w is not shell.search.entry and not inside(w, shell.pages.get("wallpaper", (None,))[0]))

# Lazy pages: only the first page exists until another is shown.
assert list(shell.pages) == ["wallpaper"], list(shell.pages)
whost, wctl = shell.pages["wallpaper"]
assert isinstance(whost, dg.EmbeddedSettingsPage) and wctl.win is whost
assert isinstance(wctl.search, Gtk.SearchEntry), "wallpaper keeps its local search"
shell.show_page("effects")
effects_host = shell.pages["effects"][0]
assert isinstance(effects_host, dg.EmbeddedSettingsPage), "Effects shows its Hyprland options"

# Pilots embed through the adapter, and pages are cached.
shell.show_page("notifications")
shell.show_page("bar")
pump()
assert len(toplevels()) == 1, toplevels()
nhost, nctl = shell.pages["notifications"]
bhost, bctl = shell.pages["bar"]
assert isinstance(nhost, dg.EmbeddedSettingsPage) and nctl.win is nhost
assert isinstance(bhost, dg.EmbeddedSettingsPage) and bctl.win is bhost
assert nhost.window is shell.win and bhost.window is shell.win
assert len([w for w in walk(nhost, []) if isinstance(w, Gtk.Button) and w.get_label() == "Send test"]) == 1
assert "bar_height" in bctl.controls
shell.show_page("effects")
shell.show_page("bar")
assert shell.pages["bar"][1] is bctl, "pages are not cached"
assert shell.stack.get_visible_child_name() == "bar"

# Selecting a sidebar row switches the page.
shell.sidebar.select_row(shell.rows["notifications"])
assert shell.current == "notifications"

# Pilots still run standalone.
nm = load("ns_661", "notifications-settings.py")
na = nm.NotificationsSettings(dg, Gtk, Pango)
assert isinstance(na.win, dg.SettingsWindow)
bs = load("bs_661", "bar-settings.py")
ba = bs.BarSettings(dg, Gtk)
assert isinstance(ba.win, dg.SettingsWindow)
na.win.show_all()
ba.win.show_all()
pump()
assert len(toplevels()) == 3, toplevels()
na.win.destroy()
ba.win.destroy()
pump()

# Part 2: Keyboard, Cursor, Windows, Wallpaper, Screensaver, Login Screen and Startup embed.
migrated = ["keyboard", "cursor", "windows", "wallpaper", "screensaver", "login", "startup"]
controllers = {}
for page in migrated:
    shell.show_page(page)
    pump(0.2)
    host, ctl = shell.pages[page]
    assert isinstance(host, dg.EmbeddedSettingsPage), page
    assert ctl.win is host and host.window is shell.win, page
    controllers[page] = ctl
assert len(toplevels()) == 1, toplevels()
assert shell.pages["wallpaper"][1] is wctl

from gi.repository import Gdk, GdkPixbuf
standalone = [
    load("kb_661", "keyboard-settings.py").KeyboardSettings(dg, Gtk),
    load("cur_661", "cursor-settings.py").run_gui(loop=False),
    load("win_661", "windows-settings.py").WindowsSettings(dg, Gtk),
    load("wp_661", "wallpaper-manager.py").Gallery(dg, Gtk, GLib, GdkPixbuf, load("wp_661", "wallpaper-manager.py").library_dir()),
    load("ss_661", "screensaver-settings.py").ScreensaverSettings(dg, Gtk),
    load("ly_661", "ly-settings.py").LoginScreenSettings(
        dg, Gtk, Gdk, GLib, load("ly_661", "ly-settings.py").config_path()),
    load("st_661", "startup-settings.py").StartupSettings(dg, Gtk),
]
for app in standalone:
    assert isinstance(app.win, dg.SettingsWindow), app
    app.win.show_all()
pump()
assert len(toplevels()) == 1 + len(standalone), toplevels()
for app in standalone:
    app.win.destroy()
pump()
assert len(toplevels()) == 1, toplevels()

# Dialogs of embedded pages use the outer window as their parent.
wp = controllers["wallpaper"]
assert getattr(wp.win, "window", None) is shell.win
seen = []
real_dialog = wp.Gtk.MessageDialog
class FakeDialog:
    def __init__(self, *args, **kwargs):
        seen.append(kwargs.get("transient_for"))
    def format_secondary_text(self, *_):
        pass
    def run(self):
        return Gtk.ResponseType.CANCEL
    def destroy(self):
        pass
wp.Gtk.MessageDialog = FakeDialog
try:
    assert wp.confirm_delete(["example.png"]) is False
finally:
    wp.Gtk.MessageDialog = real_dialog
assert seen == [shell.win], seen

# Part 3: Sound, Network, Bluetooth and Apps embed.
from gi.repository import Gdk
def wait_idle(ctls, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pump(0.1)
        if not any(getattr(c, "busy", False) for c in ctls):
            return True
    return False

part3 = {}
for page in ["sound", "network", "bluetooth", "apps"]:
    shell.show_page(page)
    pump(0.2)
    host, ctl = shell.pages[page]
    assert isinstance(host, dg.EmbeddedSettingsPage), page
    assert ctl.win is host and host.window is shell.win, page
    part3[page] = ctl
assert wait_idle([part3["network"], part3["bluetooth"]]), "network or bluetooth load did not finish"
assert len(toplevels()) == 1, toplevels()
# The same controls as the standalone panels are on the pages.
assert isinstance(part3["sound"].mute_switch, Gtk.Switch)
assert isinstance(part3["network"].wifi_switch, Gtk.Switch)
assert isinstance(part3["bluetooth"].power_switch, Gtk.Switch)
assert [w.get_label() for w in walk(part3["network"].win, []) if isinstance(w, Gtk.Button)
        and w.get_label() in ("Refresh", "Rescan")] [:1] == ["Refresh"]
app_labels = [w.get_text() for w in walk(part3["apps"].win, []) if isinstance(w, Gtk.Label)]
assert "Local AI assistant" in app_labels, app_labels
assert "Neovim" in app_labels, app_labels
# Header subtitles set by the panels do not fail on the embedded action row.
part3["sound"].refresh()
part3["network"].render(part3["network"].state)
# Pages are cached.
shell.show_page("sound")
assert shell.pages["apps"][1] is part3["apps"]
# No sort controls on the new pages.
widgets = walk(shell.win, [])
texts = [w.get_label() for w in widgets if isinstance(w, Gtk.Button) or isinstance(w, Gtk.MenuButton)]
assert not any(t and ("sort" in t.lower() or t in ("Alphabetical", "Most used", "Most recent")) for t in texts), texts
combos = [w for w in widgets if isinstance(w, Gtk.ComboBoxText)]
assert not any("sort" in (c.get_name() or "").lower() for c in combos)

# Standalone windows and corner popups are unchanged.
sound_mod = load("snd_661", "sound.py")
nm_mod = load("nm_661", "network-manager.py")
bt_mod = load("bt_661", "bluetooth.py")
apps_mod = load("apps_661", "apps-settings.py")
standalone3 = [
    sound_mod.SoundWindow(dg, Gtk, Gdk),
    nm_mod.NetworkManagerWindow(dg, Gtk, Gdk, GLib),
    bt_mod.BluetoothWindow(dg, Gtk, GLib),
    apps_mod.AppsSettings(dg, Gtk, GLib),
]
for app in standalone3:
    assert isinstance(app.win, dg.SettingsWindow), app
    app.win.show_all()
corners = [
    sound_mod.SoundWindow(dg, Gtk, Gdk, anchor="southeast"),
    nm_mod.NetworkManagerWindow(dg, Gtk, Gdk, GLib, anchor="southeast"),
    bt_mod.BluetoothWindow(dg, Gtk, GLib, anchor="southeast"),
]
for app in corners:
    assert isinstance(app.win, dg.CornerPanelWindow), app
    assert hasattr(app.win.header, "set_subtitle")
    app.win.show_all()
pump()
assert wait_idle([standalone3[1], standalone3[2], corners[1], corners[2]]), "standalone loads"
assert len(toplevels()) == 1 + len(standalone3) + len(corners), toplevels()
for app in standalone3 + corners:
    app.win.destroy()
pump()
assert len(toplevels()) == 1, toplevels()

# Dialogs of embedded Network and Bluetooth pages use the outer window as their parent.
seen = []
class FakeDialog3(Gtk.Dialog):
    def run(self):
        seen.append(self.get_transient_for())
        return Gtk.ResponseType.CANCEL
nmc = part3["network"]
real_dialog = nmc.Gtk.Dialog
nmc.Gtk.Dialog = FakeDialog3
try:
    assert nmc._confirm_forget("Example") is False
finally:
    nmc.Gtk.Dialog = real_dialog
btc = part3["bluetooth"]
real_dialog = btc.Gtk.Dialog
btc.Gtk.Dialog = FakeDialog3
try:
    assert btc._prompt_pin({"name": "Example"}) is None
finally:
    btc.Gtk.Dialog = real_dialog
assert seen == [shell.win, shell.win], seen

# Cleanup on destroy: an Apps progress timer stops, and a Network or Bluetooth load that is
# still running when the window closes does not touch the destroyed page.
appsc = part3["apps"]
appsc.pulse_source = GLib.timeout_add(120, appsc.pulse_progress)
slow = os.environ["DEMIARCH_661_SLOW_FILE"]
open(slow, "w").close()
nmc.refresh(rescan=True)
btc.refresh(scan=True)
pump(0.3)
assert nmc.busy and btc.busy, (nmc.busy, btc.busy)

# Cleanup on close: a waiting Bar spin change is written when the window is destroyed.
written = []
bar_mod = sys.modules["demiarch_bar_settings"]
real_write = bar_mod.write_setting
bar_mod.write_setting = lambda key, value: written.append((key, value))
spin = bctl.controls["bar_height"]
bctl.state["bar_height"] = int(spin.get_value())
spin.set_value(spin.get_value() + 2)
assert bctl.pending_numbers, "spin change was not queued"
shell.win.destroy()
pump()
bar_mod.write_setting = real_write
assert written and written[0][0] == "bar_height", written
assert shell.cleaned
# Embedded pages are destroyed with the window, so their own cleanup runs.
assert controllers["wallpaper"]._destroyed, "wallpaper cleanup did not run"
assert controllers["login"].closed, "login screen cleanup did not run"
assert appsc.closed, "apps cleanup did not run"
assert appsc.pulse_source == 0, "apps progress timer kept running"
assert nmc.closed and btc.closed, "network or bluetooth did not notice the close"
os.remove(slow)
pump(3.5)
print("gui ok")
'''

INSTANCE_CHILD = r'''
import os, sys, time
'''



PART4_CHILD = r'''
import importlib.machinery, importlib.util, os, sys, time, json, subprocess
HYPR = sys.argv[1]
sys.path.insert(0, HYPR)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
import demiarch_gtk as dg

def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

def toplevels():
    return [w for w in Gtk.Window.list_toplevels() if w.get_visible()]

def walk(widget, out):
    out.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            walk(child, out)
    return out

def pump(seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

def hypr_log():
    path = os.environ["HYPR_LOG_661"]
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [line.strip() for line in fh if line.strip()]

def clear_log():
    if os.path.exists(os.environ["HYPR_LOG_661"]):
        os.remove(os.environ["HYPR_LOG_661"])

def start_preview(app):
    app.draft["DP-1"]["scale"] = 1.5
    app.on_apply(None)
    assert app._tx is not None and app._confirm_popup is not None, "preview did not start"

def reverted(app):
    assert app._tx is None, "unconfirmed preview not reverted"
    assert app._countdown_id is None, "countdown timer kept running"
    assert app._confirm_popup is None, "confirm dialog stayed"
    calls = hypr_log()
    assert any('output = "DP-1"' in c and "scale = 1," in c for c in calls), calls

dg.init()
sw = load("settings_window_661", "settings-window.py")
disp = load("disp_661", "displays.py")

# Displays embeds in the combined window, and still runs standalone.
shell = sw.SettingsShell(dg, Gtk, GLib)
shell.win.show_all()
pump()
shell.show_page("displays")
pump(0.3)
dhost, dctl = shell.pages["displays"]
assert isinstance(dhost, dg.EmbeddedSettingsPage), "displays not embedded"
assert dctl.win is dhost and dhost.window is shell.win
assert dctl.embedded
assert len(toplevels()) == 1, toplevels()
assert [m["name"] for m in dctl.live_monitors] == ["DP-1", "HDMI-A-1"], dctl.live_monitors
shell.show_page("updates")
shell.show_page("displays")
assert shell.pages["displays"][1] is dctl, "displays page not cached"

real_main = Gtk.main
Gtk.main = lambda: None
try:
    disp.run_gui()
finally:
    Gtk.main = real_main
standalone = [w for w in Gtk.Window.list_toplevels() if w.get_visible() and w is not shell.win
              and not isinstance(w, Gtk.Dialog)]
assert len(standalone) == 1, standalone
assert "demiarch-settings" in standalone[0].get_style_context().list_classes()
standalone[0].destroy()
pump()

# The confirm/revert dialog belongs to the outer window.
start_preview(dctl)
dlg = dctl._confirm_popup
assert dlg.get_transient_for() is shell.win, dlg.get_transient_for()
assert dlg.get_visible()
clear_log()
shell.win.destroy()
pump()
reverted(dctl)
assert not dlg.get_visible()

# Switching away keeps a preview (pages are cached); destroying the page reverts it.
shell = sw.SettingsShell(dg, Gtk, GLib)
shell.win.show_all()
pump()
shell.show_page("displays")
pump(0.3)
dctl = shell.pages["displays"][1]
start_preview(dctl)
shell.show_page("updates")
pump()
assert dctl._tx is not None, "switching pages reverted the preview"
clear_log()
dctl.win.destroy()
pump()
reverted(dctl)

# Shutdown (SIGTERM quits the loop without destroying windows) reverts a pending preview.
start_preview(dctl)
clear_log()
shell.revert_pending()
reverted(dctl)
shell.win.destroy()
pump()

# Updates: mocked status, channel and schedule, no network on open, Open Updater command.
shell = sw.SettingsShell(dg, Gtk, GLib)
shell.win.show_all()
pump()
shell.show_page("updates")
pump(0.5)
uhost, uctl = shell.pages["updates"]
assert isinstance(uhost, dg.EmbeddedSettingsPage) and uctl.win is uhost
assert len(toplevels()) == 1, toplevels()
assert uctl.version_label.get_text() == "0.1.30", uctl.version_label.get_text()
assert uctl.status_label.get_text() == "2 newer demiArch releases available (latest v0.1.32)", uctl.status_label.get_text()
assert uctl.channel_label.get_text() == "Staging", uctl.channel_label.get_text()
assert uctl.schedule_label.get_text() == "Automatic updates are on: weekly on Friday at 03:30", uctl.schedule_label.get_text()
assert not os.path.exists(os.environ["NET_LOG_661"]), "opening Updates reached the network"
assert uctl.open_btn.get_label() == "Open Updater"
labels = [w.get_label() for w in walk(uhost, []) if isinstance(w, (Gtk.Button, Gtk.MenuButton))]
assert not any(t and "sort" in t.lower() for t in labels), labels
launched = []
real_popen = subprocess.Popen
class FakeProc:
    pass
def fake_popen(cmd, *a, **k):
    launched.append(list(cmd))
    return FakeProc()
subprocess.Popen = fake_popen
try:
    uctl.open_btn.clicked()
    uctl.channel_btn.clicked()
finally:
    subprocess.Popen = real_popen
assert launched[0] == ["bash", os.path.join(HYPR, "settings.sh"), "launch", "update"], launched
assert launched[1][:2] == ["bash", os.path.join(HYPR, "channel.sh")], launched
assert not os.path.exists(os.environ["NET_LOG_661"]), "Updates reached the network"
shell.win.destroy()
pump()
print("part4 ok")
'''


PART5_CHILD = r'''
import importlib.machinery, importlib.util, os, sys, time, json
HYPR = sys.argv[1]
sys.path.insert(0, HYPR)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib
import demiarch_gtk as dg

def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

def pump(seconds=0.4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

def walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from walk(child)

def inside(widget, ancestor):
    parent = widget.get_parent()
    while parent is not None:
        if parent is ancestor:
            return True
        parent = parent.get_parent()
    return False

dg.init()
sw = load("settings_window_661_p5", "settings-window.py")
store = load("hyprland_store_661_p5", "hyprland-settings.py")
shell = sw.SettingsShell(dg, Gtk, GLib)
shell.win.show_all()
pump()

schema_index = {opt["key"]: i for i, opt in enumerate(store.OPTIONS)}


def display_order(keys):
    """The order hyprland-settings.py renders rows: grouped by category and subsection,
    groups and rows in schema order."""
    wanted = set(keys)
    groups, order = {}, []
    for opt in store.OPTIONS:
        if opt["key"] not in wanted:
            continue
        sec = (opt["category"], opt.get("subsection") or "")
        if sec not in groups:
            groups[sec] = []
            order.append(sec)
        groups[sec].append(opt["key"])
    return [k for sec in order for k in groups[sec]]
toplevels = lambda: [w for w in Gtk.Window.list_toplevels() if w.get_visible()]

for _category, (page, _title, _ids, _schema) in sw.pages():
    shell.show_page(page)
    pump(0.6)
    widget = shell.pages[page][0]
    layout = shell.layouts[page]
    rows = [w for w in walk(widget) if getattr(w, "demiarch_hyprland_key", None)]
    keys = [w.demiarch_hyprland_key for w in rows]
    visible, hidden = sw.page_hyprland_keys(page, store.OPTIONS)
    schema_keys = [k for k in keys if k in schema_index]
    assert sorted(schema_keys) == sorted(visible + hidden), (page, sorted(schema_keys), sorted(visible + hidden))
    assert not (set(keys) & sw.DUPLICATE_HYPRLAND_KEYS), (page, keys)
    assert not (set(keys) & sw.DUPLICATE_CURSOR_ROWS), (page, keys)
    adv = layout.advanced
    if page in sw.NO_ADVANCED_PAGES:
        assert adv is None, page
        assert not any(isinstance(w, dg.AdvancedSection) for w in walk(widget)), page
        continue
    assert isinstance(adv, dg.AdvancedSection), page
    assert not adv.get_expanded(), (page, "Advanced starts collapsed")
    outside = [w.demiarch_hyprland_key for w in rows if not inside(w, adv)]
    in_adv = [w.demiarch_hyprland_key for w in rows if inside(w, adv)]
    assert [k for k in outside if k in schema_index] == display_order(visible), (page, outside, visible)
    assert [k for k in in_adv if k in schema_index] == display_order(hidden), (page, in_adv, hidden)
    # The dedicated panel comes first, then the Hyprland options, then Advanced.
    box = layout._content_box()
    children = box.get_children()
    if adv in children:
        assert children[-1] is adv, (page, "Advanced is not last")
        for ctl in layout.hypr:
            if ctl.widget in children and not inside(ctl.widget, adv):
                first_hypr = children.index(ctl.widget)
                assert all(c is adv or c in [h.widget for h in layout.hypr]
                           for c in children[first_hypr:]), (page, "panel content after Hyprland options")
    entries = [getattr(w, "demiarch_row_id", None) for w in walk(adv)]
    if page in ("notifications", "screensaver", "bar", "windows", "keyboard", "startup", "login", "datetime"):
        assert "reset" in entries, (page, "reset button not in Advanced", entries)
        if layout.host is not None:
            labels = [b.get_label() or "" for b in layout._header_buttons()]
            assert not any(l.startswith("Reset") for l in labels), (page, labels)
    if page == "cursor":
        assert "cursor:invisible" in in_adv and "cursor:invisible" not in outside
    if page == "bar":
        assert "rounding_power" in entries and "outer_border_ring" in entries, entries
    if page == "displays":
        assert "displays-bitdepth" in entries and "displays-position" in entries, entries
    widgets = list(walk(widget))
    # Only a panel's own local filter (Wallpaper, the Startup app picker) may be a search field.
    assert not any(isinstance(w, Gtk.SearchEntry) for w in widgets
                   if page not in ("wallpaper", "startup")), page
    texts = [w.get_label() for w in widgets if isinstance(w, Gtk.Button)]
    assert not any(t and "sort" in t.lower() for t in texts), (page, texts)
    assert not any(isinstance(w, Gtk.ListBox) and w is not shell.sidebar and
                   getattr(w, "category", None) for w in widgets), page

assert len(toplevels()) == 1, toplevels()

# reveal_child opens Advanced and is safe for part 6's search.
shell.show_page("cursor")
pump()
lay = shell.layouts["cursor"]
assert lay.reveal("cursor:invisible")
pump()
assert lay.advanced.get_expanded()
lay.advanced.set_expanded(False)

# The standalone Hyprland settings window keeps its category list, search and reset buttons.
ctl, _gtk = store.create_window()
ctl.win.show_all()
pump()
standalone = list(walk(ctl.win))
assert len(ctl.cat_rows) == len(store.CATEGORIES), len(ctl.cat_rows)
assert isinstance(ctl.search_entry, Gtk.SearchEntry)
labels = [w.get_label() for w in standalone if isinstance(w, Gtk.Button)]
assert "Reset Category" in labels and "Reset All" in labels, labels
assert not getattr(ctl, "embedded", False)
assert len(toplevels()) == 2, toplevels()
ctl.win.destroy()
pump()
shell.win.destroy()
pump()
print("part5 ok")
'''

def card_layout_keys():
    """The layout option keys the Windows panel's tiling layout card edits (tiling-layout.py)."""
    import re
    with open(os.path.join(HYPR, "tiling-layout.py"), encoding="utf-8") as fh:
        return re.findall(r'opt\("([^"]+)"', fh.read())


class Part5DistributionTests(unittest.TestCase):
    """Part 5 of 7 for #661: every Hyprland schema option lands on exactly one page, or is
    hidden as a duplicate of a panel control, and every Advanced entry names a real key or row."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load("settings_window_661_dist", "settings-window.py")
        with open(os.path.join(HYPR, "hyprland-settings-schema.json"), encoding="utf-8") as fh:
            cls.schema = json.load(fh)
        cls.store = load("hyprland_store_661_dist", "hyprland-settings.py")

    def test_every_schema_option_lands_on_exactly_one_page(self):
        options = self.schema["options"]
        self.assertEqual(len(options), 405)
        category_page = {}
        for _c, (page, _t, _i, cats) in self.mod.pages():
            for cat in cats:
                self.assertNotIn(cat, category_page)
                category_page[cat] = page
        placed = {}
        for opt in options:
            self.assertIn(opt["category"], category_page, opt["key"])
            placed.setdefault(opt["key"], []).append(category_page[opt["category"]])
        self.assertTrue(all(len(v) == 1 for v in placed.values()))
        shown = {}
        for _c, (page, _t, _i, _cats) in self.mod.pages():
            visible, hidden = self.mod.page_hyprland_keys(page, options)
            for key in visible + hidden:
                shown.setdefault(key, []).append(page)
        duplicates = set(self.mod.DUPLICATE_HYPRLAND_KEYS)
        self.assertEqual(duplicates, {
            "general:border_size", "decoration:rounding", "general:gaps_in", "general:gaps_out",
            "animations:enabled", "decoration:wobble:enabled",
            "input:sensitivity", "input:accel_profile", "input:touchpad:scroll_factor",
            "input:touchpad:natural_scroll", "input:touchpad:tap-to-click",
            "input:numlock_by_default", "render:cm_auto_hdr",
        } | set(card_layout_keys()))
        keys = {opt["key"] for opt in options}
        self.assertTrue(duplicates <= keys)
        self.assertEqual(set(shown), keys - duplicates)
        self.assertTrue(all(len(v) == 1 for v in shown.values()))
        for key in duplicates:
            self.assertNotIn(key, shown)

    def test_layout_duplicates_are_exactly_the_tiling_card_options(self):
        card = card_layout_keys()
        self.assertEqual(len(card), 34)
        hidden = {k for k in self.mod.DUPLICATE_HYPRLAND_KEYS
                  if k.split(":")[0] in ("layout", "dwindle", "master", "scrolling")}
        self.assertEqual(hidden, set(card))
        self.assertNotIn("general:layout", self.mod.DUPLICATE_HYPRLAND_KEYS)

    def test_duplicates_are_edited_by_a_panel(self):
        with open(os.path.join(HYPR, "common-settings.py"), encoding="utf-8") as fh:
            common = fh.read()
        card = set(card_layout_keys())
        for key in self.mod.DUPLICATE_HYPRLAND_KEYS:
            if key in card:
                continue  # edited by the tiling layout card, checked separately
            self.assertIn('"' + key + '"', common, key)

    def test_advanced_entries_refer_to_real_keys_or_rows(self):
        keys = {opt["key"] for opt in self.schema["options"]}
        pages = {p for _c, (p, _t, _i, _s) in self.mod.pages()}
        self.assertEqual(set(self.mod.ADVANCED) | set(self.mod.NO_ADVANCED_PAGES), pages)
        self.assertFalse(set(self.mod.ADVANCED) & set(self.mod.NO_ADVANCED_PAGES))
        category_page = {cat: page for _c, (page, _t, _i, cats) in self.mod.pages() for cat in cats}
        by_key = {opt["key"]: opt["category"] for opt in self.schema["options"]}
        for page, entries in self.mod.ADVANCED.items():
            self.assertEqual(len(entries), len(set(entries)), page)
            for entry in entries:
                if entry in keys:
                    self.assertEqual(category_page[by_key[entry]], page, (page, entry))
                    self.assertNotIn(entry, self.mod.DUPLICATE_HYPRLAND_KEYS, entry)
                else:
                    self.assertIn(entry, self.mod.PANEL_ROW_IDS, (page, entry))
        self.assertIn("cursor:invisible", self.mod.ADVANCED["cursor"])


PART6_HEADLESS = r"""
import builtins, importlib.machinery, importlib.util, io, json, os, subprocess, sys

HYPR = sys.argv[1]
def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

sw = load("settings_window_661_search", "settings-window.py")
opened = []
real_open = builtins.open
def tracked_open(file, *args, **kwargs):
    opened.append(os.path.abspath(os.fspath(file)))
    return real_open(file, *args, **kwargs)
def forbidden(*args, **kwargs):
    raise AssertionError("building the search index started a process")
builtins.open = tracked_open
io.open = tracked_open
subprocess.Popen = forbidden
ss = sw.search_module()
index = ss.build_index(sw)
print(json.dumps({"index": index, "opened": opened, "gtk": "gi.repository.Gtk" in sys.modules}))
"""

PART6_CHILD = r"""
import importlib.machinery, importlib.util, os, sys, time, json
HYPR = sys.argv[1]
sys.path.insert(0, HYPR)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib
from gi.repository import Gdk
import demiarch_gtk as dg

def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

def pump(seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

def walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from walk(child)

def snapshot():
    files = {}
    for folder in (os.environ["XDG_CONFIG_HOME"], os.environ["XDG_STATE_HOME"]):
        for base, _dirs, names in os.walk(folder):
            for name in names:
                path = os.path.join(base, name)
                if os.path.isfile(path):
                    with open(path, "rb") as fh:
                        files[path] = fh.read()
    log = os.environ["HYPR_LOG_661"]
    commands = b""
    if os.path.exists(log):
        with open(log, "rb") as fh:
            commands = fh.read()
    return files, commands

def values():
    out = []
    for w in walk(shell.win):
        if isinstance(w, Gtk.Switch):
            out.append(("switch", w.get_active()))
        elif isinstance(w, Gtk.ToggleButton):
            out.append(("toggle", w.get_active()))
        elif isinstance(w, Gtk.Range):
            out.append(("range", w.get_value()))
        elif isinstance(w, Gtk.ComboBox):
            out.append(("combo", w.get_active()))
    return out

def escape():
    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    event.keyval = Gdk.KEY_Escape
    event.window = shell.win.get_window()
    shell.win.emit("key-press-event", event)
    pump(0.1)

HIGHLIGHT = "demiarch-search-highlight"
def highlighted(widget):
    return widget is not None and widget.get_style_context().has_class(HIGHLIGHT)

dg.init()
sw = load("settings_window_661_p6", "settings-window.py")
shell = sw.SettingsShell(dg, Gtk, GLib)
shell.win.show_all()
pump()
ui = shell.search
ss = shell._search_module
assert list(shell.pages) == ["wallpaper"], list(shell.pages)
assert ui.entry.get_parent() is not None
assert shell.win.get_focus() is ui.entry, shell.win.get_focus()
assert ui.column.get_children()[0] is ui.entry

before = snapshot()
wallpaper, wallpaper_ctl = shell.pages["wallpaper"]
wallpaper_ctl.search.set_text("zzz-no-wallpaper")
ui.entry.set_text("LIBRARY")
assert ui.stack.get_visible_child_name() == "results"
first = ui.list.get_row_at_index(0)
assert first.entry["id"] == "wallpaper/library", first.entry
labels = [w.get_text() for w in walk(first) if isinstance(w, Gtk.Label)]
assert "Appearance › Wallpaper & Theme" in labels, labels

# Escape clears an active search without closing the window.
escape()
assert ui.entry.get_text() == "", ui.entry.get_text()
assert ui.stack.get_visible_child_name() == "pages"
assert not shell.cleaned and shell.win.get_visible()

ui.entry.set_text("this-setting-does-not-exist")
assert ui.results == []
ui.entry.emit("activate")
assert list(shell.pages) == ["wallpaper"]

# Enter opens the result, expanding Cursor's Advanced section.
ui.entry.set_text("cursor:invisible")
ui.entry.emit("activate")
pump(0.5)
assert shell.current == "cursor", shell.current
target = ui.last_target
assert target is not None and getattr(target, "demiarch_hyprland_key", None) == "cursor:invisible"
assert shell.layouts["cursor"].advanced.get_expanded()
assert highlighted(target)
assert target.get_mapped(), "the highlighted row is not visible"
assert shell.win.get_focus() is target, shell.win.get_focus()
scroll = dg.scrolled_ancestor(target)
assert scroll is not None
coords = target.translate_coordinates(scroll, 0, 0)
assert coords is not None and -1 <= coords[1] < scroll.get_allocated_height(), coords

pump(2.1)
assert not highlighted(target), "the highlight did not end"
assert ui.highlighted is None

# A click on a result opens a panel setting; a local filter hiding it is cleared.
ui.entry.set_text("Color Scheme")
rows = [r for r in ui.list.get_children() if r.entry and r.entry["id"] == "wallpaper/color-scheme"]
assert rows
ui.list.emit("row-activated", rows[0])
pump()
assert shell.current == "wallpaper"
assert getattr(ui.last_target, "demiarch_row_id", None) == "color-scheme"
ui.last_target.hide()
ui.jump(ss.resolve(shell.search_index, "wallpaper/color-scheme"))
assert wallpaper_ctl.search.get_text() == "", wallpaper_ctl.search.get_text()
ui.last_target.show()
pump()

# An asynchronously loaded page: Network reads nmcli in the background and adds its
# sections only after that command returns.
nmcli_path = os.path.join(os.path.dirname(os.environ["HYPR_LOG_661"]), "bin", "nmcli")
with open(nmcli_path, "rb") as fh:
    original_nmcli = fh.read()
with open(nmcli_path, "w", encoding="utf-8") as fh:
    fh.write('\n'.join([
        '#!/usr/bin/env bash',
        'case "$*" in',
        '  *"general"*) /bin/sleep 0.6; echo running ;;',
        '  *"device status"*) echo wlan0:wifi:connected:SearchFixtureNetwork7731 ;;',
        '  *"radio wifi"*) echo enabled ;;',
        'esac',
        'exit 0',
        '',
    ]))
os.environ["NMCLI_BIN"] = nmcli_path
assert "network" not in shell.pages
ui.clear_highlight()
ui.last_target = None
network_entry = ss.resolve(shell.search_index, "network/saved-profiles")
assert shell.jump_to_setting("network/saved-profiles")
assert shell.current == "network"
assert ui.find(network_entry) is None
assert ui.last_target is None
assert ui.jump_source is not None
deadline = time.monotonic() + 5
while ui.last_target is None and time.monotonic() < deadline:
    pump(0.05)
pump(0.3)
assert ui.last_target is not None, "the asynchronously loaded network section was not found"
assert getattr(ui.last_target, "demiarch_row_id", None) == "saved-profiles", ui.last_target
assert highlighted(ui.last_target)
assert ui.note is None
index_text = json.dumps(shell.search_index)
assert "SearchFixtureNetwork7731" not in index_text
assert "SearchFixtureNetwork7731" not in json.dumps(ss.build_index(sw))

# An optional control that does not exist in the current state opens its page immediately
# and leaves a short, non-error note.
for ident, page in (("network/network-profile-edit", "network"), ("apps/apps-sync", "apps")):
    assert shell.jump_to_setting(ident)
    assert shell.current == page, (ident, shell.current)
    assert ui.jump_source is None, ident
    assert ui.note is not None and ui.note.get_visible(), ident
    assert "isn't available right now" in ui.note.get_text(), ui.note.get_text()
    assert ui.note.get_parent() is shell.pages[page][0], ident
ui.jump(ss.resolve(shell.search_index, "windows/tiling-layout"))
assert ui.note is None
pump()
with open(nmcli_path, "wb") as fh:
    fh.write(original_nmcli)
os.environ.pop("NMCLI_BIN", None)

# A target that never appears on an asynchronous page stops waiting after the timeout.
saved_timeout = ss.SEARCH_TIMEOUT_MS
ss.SEARCH_TIMEOUT_MS = 300
missing = dict(ss.resolve(shell.search_index, "displays/resolution"), widget="does-not-exist")
ui.jump(missing)
assert ui.jump_source is not None
pump(0.7)
assert ui.jump_source is None
assert "Could not find" in shell.win.status.get_text(), shell.win.status.get_text()
ss.SEARCH_TIMEOUT_MS = saved_timeout

# Every indexed entry that exists in this environment resolves to its widget.
conditional = {
    "network/active-connections", "network/wifi-networks", "network/vpn",
    "network/network-profile-edit", "apps/apps-sync",
}
unresolved = []
for _category, (page, *_rest) in sw.pages():
    shell.show_page(page)
    pump(0.5)
    for entry in shell.search_index:
        if entry["page"] != page:
            continue
        widget = ui.find(entry)
        if widget is None:
            if entry["id"] not in conditional and not entry.get("fallback"):
                unresolved.append(entry["id"])
        else:
            top = widget
            while top.get_parent() is not None:
                top = top.get_parent()
            assert top is shell.win, (entry["id"], "widget is detached")
assert not unresolved, unresolved

# Options of another tiling layout lead to the layout card without switching layouts.
assert shell.jump_to_setting("master:mfact")
pump(0.9)
assert shell.current == "windows"
assert getattr(ui.last_target, "demiarch_row_id", None) in ("master:mfact", "tiling-layout")

saved_values = values()
for query in ("hide cursor", "wireless", "monitor", "volume", "xkb", "clock"):
    ui.entry.set_text(query)
    pump(0.05)
ui.clear()
assert values() == saved_values, "searching changed a control"
after = snapshot()
assert after[0] == before[0], ("searching wrote settings", set(after[0]) ^ set(before[0]),
                               [p for p in after[0] if after[0].get(p) != before[0].get(p)])
bad = [line for line in after[1].decode().splitlines()
       if line.split() and line.split()[0] in ("keyword", "eval", "dispatch", "reload", "repl")]
assert not bad, bad

# With no active search, Escape keeps closing the window.
escape()
assert shell.cleaned, "Escape did not close the window when the search was empty"
print("part6 ok")
"""


class Part6SearchIndexTests(unittest.TestCase):
    """Part 6 of 7 for #661: the search index and matching, without a display."""

    @classmethod
    def setUpClass(cls):
        cls.sw = load("settings_window_661_p6_index", "settings-window.py")
        cls.ss = cls.sw.search_module()
        cls.index = cls.ss.build_index(cls.sw)
        with open(os.path.join(HYPR, "hyprland-settings-schema.json"), encoding="utf-8") as fh:
            cls.options = json.load(fh)["options"]

    def ids(self, query):
        return [entry["id"] for entry in self.ss.search(self.index, query)]

    def test_every_entry_resolves_to_a_page_and_widget(self):
        import ast
        pages = {page for _c, (page, *_rest) in self.sw.pages()}
        ids = [entry["id"] for entry in self.index]
        self.assertEqual(len(ids), len(set(ids)), "duplicate search ids")
        sources = {}
        for name in os.listdir(HYPR):
            path = os.path.join(HYPR, name)
            if name.endswith(".py") and name != "settings_search.py" and os.path.isfile(path):
                with open(path, encoding="utf-8", errors="replace") as fh:
                    sources[name] = fh.read()
        strings = set()
        for name, text in sources.items():
            if not any(marker in name for marker in ("settings", "windows", "sound", "bluetooth",
                                                     "network", "apps", "displays", "wallpaper",
                                                     "tiling-layout", "demiarch_gtk")):
                continue
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    strings.add(node.value)
        card = set(card_layout_keys())
        expected = {}
        for page in pages:
            visible, advanced = self.sw.page_hyprland_keys(page, self.options)
            for key in visible + advanced:
                expected[key] = page
        self.assertEqual({e["id"]: e["page"] for e in self.index if e["kind"] == "hyprland"},
                         expected)
        for entry in self.index:
            with self.subTest(entry=entry["id"]):
                self.assertIn(entry["page"], pages)
                self.assertTrue(entry["label"])
                self.assertTrue(entry["breadcrumb"])
                self.assertIs(self.ss.resolve(self.index, entry["id"]), entry)
                if entry["kind"] == "page":
                    self.assertEqual(entry["widget"], "")
                elif entry["kind"] == "hyprland":
                    self.assertEqual(entry["widget"], entry["id"])
                else:
                    self.assertEqual(entry["id"], entry["page"] + "/" + entry["widget"])
                    self.assertTrue(entry["widget"])
                    if entry["widget"] == "reset":
                        self.assertIn("reset", self.sw.ADVANCED[entry["page"]])
                    elif entry["widget"] in card and entry["page"] == "windows":
                        self.assertIn(entry["widget"], strings)
                    elif entry["id"] == "shortcuts/cheatsheet":
                        self.assertEqual(self.sw.launch_ids("shortcuts"), ("keys",))
                    else:
                        self.assertTrue(entry["widget"] in strings or entry["label"] in strings,
                                        (entry["id"], entry["label"]))
                if entry["fallback"]:
                    self.assertIn(entry["fallback"], ids)
        for key in self.sw.DUPLICATE_HYPRLAND_KEYS:
            self.assertNotIn(key, [e["id"] for e in self.index if e["kind"] == "hyprland"])
            found = self.ss.resolve(self.index, key)
            self.assertIsNotNone(found, key)
            self.assertEqual(found["kind"], "panel", key)

    def test_registry_text_is_indexed(self):
        registry = self.ss.read_registry(self.sw)
        self.assertEqual(set(registered_ids()), set(registry))
        for _category, (page, _title, ids, _schema) in self.sw.pages():
            entry = self.ss.resolve(self.index, "page/" + page)
            for ident in ids:
                for key in ("Name", "Comment"):
                    self.assertIn(self.ss.normalize(registry[ident].get(key, "")), entry["_all"])
                for word in registry[ident].get("Keywords", "").split(";"):
                    if word:
                        self.assertIn(self.ss.normalize(word), entry["_all"])

    def test_matching_separators_and_all_words(self):
        self.assertEqual(self.ss.normalize("Cursor:HIDE-on_key.press"), "cursor hide on key press")
        baseline = self.ids("cursor hide on key press")
        self.assertTrue(baseline)
        for sep in (":", "-", "_", "."):
            self.assertEqual(self.ids(sep.join(("CURSOR", "Hide", "On", "Key", "Press"))), baseline)
        for entry in self.ss.search(self.index, "cursor timeout"):
            self.assertIn("cursor", entry["_all"])
            self.assertIn("timeout", entry["_all"])
        self.assertEqual(self.ids("cursor zzzz-not-a-setting"), [])
        self.assertEqual(self.ids("   "), [])

    def test_ranking(self):
        def entry(ident, label, description=""):
            e = dict(self.index[0])
            e.update(id=ident, kind="panel", key="", label=label, description=description)
            e["_key"] = ""
            e["_id"] = ""
            e["_label"] = self.ss.normalize(label)
            e["_primary"] = e["_label"]
            e["_other"] = self.ss.normalize(description)
            e["_all"] = e["_primary"] + " " + e["_other"]
            return e
        index = [
            entry("description", "Other", "Changes the zebra"),
            entry("contains", "Big zebra", ""),
            entry("prefix", "Zebra stripes", ""),
            entry("exact", "Zebra", ""),
        ]
        self.assertEqual([e["id"] for e in self.ss.search(index, "zebra")],
                         ["exact", "prefix", "contains", "description"])
        self.assertEqual(self.ss.search(self.index, "CURSOR:INVISIBLE")[0]["id"], "cursor:invisible")
        self.assertEqual(self.ss.search(self.index, "resolution")[0]["id"], "displays/resolution")

    def test_synonyms(self):
        for query in ("hide cursor", "invisible cursor"):
            self.assertEqual(self.ids(query)[0], "cursor:invisible", query)
        pairs = (
            (("Wi-Fi", "wifi", "wireless"), ("page/network", "network/wifi")),
            (("monitor", "display", "screen"), ("page/displays",)),
            (("audio", "volume", "sound"), ("page/sound",)),
            (("clock", "time"), ("page/datetime",)),
            (("keyboard layout", "xkb"), ("input:kb_layout",)),
        )
        for queries, expected in pairs:
            for query in queries:
                for ident in expected:
                    with self.subTest(query=query, entry=ident):
                        self.assertIn(ident, self.ids(query))

    def test_index_reads_only_static_files(self):
        tmp = tempfile.mkdtemp(prefix="demiarch-661-search-")
        try:
            env = isolated_env(tmp)
            env.pop("DISPLAY", None)
            config = os.path.join(env["XDG_CONFIG_HOME"], "demiarch")
            os.makedirs(config, exist_ok=True)
            with open(os.path.join(config, "hyprland-settings.json"), "w", encoding="utf-8") as fh:
                json.dump({"private": "LiveSecretNetwork7731"}, fh)
            with open(os.path.join(config, "tiling-layout"), "w", encoding="utf-8") as fh:
                fh.write("LiveSecretDevice7731\n")
            res = subprocess.run([sys.executable, "-c", PART6_HEADLESS, HYPR], env=env,
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            data = json.loads(res.stdout)
            self.assertFalse(data["gtk"], "the index needs no display")
            allowed = {
                os.path.realpath(os.path.join(HYPR, "hyprland-settings-schema.json")),
                os.path.realpath(os.path.join(HYPR, "tiling-layout.py")),
            }
            for path in data["opened"]:
                real = os.path.realpath(path)
                if os.path.dirname(real) == os.path.realpath(REGISTRY):
                    self.assertTrue(real.endswith(".desktop"), path)
                else:
                    self.assertIn(real, allowed, path)
            text = json.dumps(data["index"])
            self.assertNotIn("LiveSecret", text)
            self.assertEqual([e["id"] for e in data["index"]], [e["id"] for e in self.index])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_profiles_and_command_line(self):
        for mode in ("floating", "tiling"):
            with open(os.path.join(REPO, "desktops", mode, "profile.conf"), encoding="utf-8") as fh:
                self.assertIn("shared/hypr/settings_search.py:hypr/settings_search.py", fh.read())
        tmp = tempfile.mkdtemp(prefix="demiarch-661-search-cli-")
        try:
            env = isolated_env(tmp)
            env.pop("DISPLAY", None)
            for args, message in (
                (["--setting"], "--setting needs a setting key"),
                (["--setting", "no-such-setting"], "there is no setting called no-such-setting"),
                (["--setting="], "there is no setting called"),
            ):
                res = subprocess.run(["bash", SETTINGS, "window", *args], env=env,
                                     capture_output=True, text=True, timeout=30)
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                self.assertIn(message, res.stderr)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


PART6_CLI = PART6_CHILD.split("dg.init()\n")[0] + r"""
import demiarch_gtk
errors = []

def run():
    script_done = {"step": 0}
    def check():
        try:
            shells = [w for w in Gtk.Window.list_toplevels()
                      if getattr(w, "dismiss_search", None) is not None]
            assert shells, "no settings window"
            win = shells[0]
            modes = [w for w in walk(win)
                     if w.get_style_context().has_class("demiarch-search-highlight")]
            assert modes, "the command-line setting was not highlighted"
            keys = [getattr(w, "demiarch_hyprland_key", None) for w in modes]
            if script_done["step"] == 0:
                assert keys == ["cursor:invisible"], keys
                import subprocess
                second = subprocess.Popen(
                    ["bash", os.path.join(HYPR, "settings.sh"), "window",
                     "--setting", "input:kb_layout"])
                script_done["second"] = second
                script_done["step"] = 1
                GLib.timeout_add(700, check)
                return False
            assert keys == ["input:kb_layout"], keys
            assert script_done["second"].wait(timeout=5) == 0
            print("part6 cli ok", flush=True)
        except BaseException:
            import traceback
            traceback.print_exc()
            errors.append(True)
        for w in Gtk.Window.list_toplevels():
            if getattr(w, "dismiss_search", None) is not None:
                w.destroy()
        if Gtk.main_level():
            Gtk.main_quit()
        return False
    GLib.timeout_add(900, check)
    real_main()

real_main = Gtk.main
Gtk.main = run
sw = load("settings_window_661_p6_cli", "settings-window.py")
code = sw.main(["settings-window.py", "--setting", "cursor:invisible"])
sys.exit(1 if errors or code else 0)
"""


class SettingsWindowGuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-661-gui-")
        self.env = isolated_env(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add_part3_mocks(self):
        """Mock pactl, nmcli, bluetoothctl and demiarch for the Sound, Network, Bluetooth
        and Apps pages. With DEMIARCH_661_SLOW_FILE present, nmcli and bluetoothctl take
        3 seconds, so a load can still be running when the window is destroyed."""
        bindir = os.path.join(self.tmp, "bin")
        slow = os.path.join(self.tmp, "slow")
        self.env["DEMIARCH_661_SLOW_FILE"] = slow
        mocks = {
            "pactl": "#!/usr/bin/env bash\ncase \"$*\" in\n  *json*) echo '[]' ;;\nesac\nexit 0\n",
            "nmcli": "#!/usr/bin/env bash\n[[ -e " + slow + " ]] && sleep 3\nexit 0\n",
            "bluetoothctl": "#!/usr/bin/env bash\n[[ -e " + slow + " ]] && sleep 3\n"
                            "echo 'Controller 00:11:22:33:44:55 test'\necho 'Powered: yes'\nexit 0\n",
            "demiarch-mock": "#!/usr/bin/env bash\n"
                             "echo '{\"apps\": [{\"id\": \"nvim\", \"name\": \"Neovim\", "
                             "\"state\": \"installed\"}], \"assistant\": {\"enabled\": false}}'\n",
        }
        for name, body in mocks.items():
            path = os.path.join(bindir, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.env["DEMIARCH_COMMAND"] = os.path.join(bindir, "demiarch-mock")

    def add_part4_mocks(self):
        bindir = os.path.join(self.tmp, "bin")
        hypr_log = os.path.join(self.tmp, "hyprctl.log")
        net_log = os.path.join(self.tmp, "network.log")
        launch_log = os.path.join(self.tmp, "launch.log")
        self.env["HYPR_LOG_661"] = hypr_log
        self.env["NET_LOG_661"] = net_log
        monitors = os.path.join(self.tmp, "monitors.json")
        with open(monitors, "w", encoding="utf-8") as fh:
            fh.write(json.dumps([
                {"name": "DP-1", "description": "Dell U2723QE", "make": "Dell", "model": "U2723QE",
                 "serial": "A1", "width": 3840, "height": 2160, "refreshRate": 60.0, "x": 0, "y": 0,
                 "scale": 1.0, "transform": 0, "disabled": False, "focused": True, "vrr": False,
                 "currentFormat": "XRGB8888",
                 "availableModes": ["3840x2160@60.00Hz", "1920x1080@60.00Hz"]},
                {"name": "HDMI-A-1", "description": "LG 27GL850", "make": "LG", "model": "27GL850",
                 "serial": "B2", "width": 2560, "height": 1440, "refreshRate": 144.0, "x": 3840,
                 "y": 0, "scale": 1.0, "transform": 0, "disabled": False, "focused": False,
                 "vrr": False, "currentFormat": "XRGB8888",
                 "availableModes": ["2560x1440@144.00Hz", "1920x1080@60.00Hz"]},
            ]))
        state = os.path.join(self.tmp, "state.conf")
        with open(state, "w", encoding="utf-8") as fh:
            fh.write('DEMIARCH_VERSION="0.1.30"\nDEMIARCH_CHANNEL=staging\n')
        cache_dir = os.path.join(self.env["XDG_CACHE_HOME"], "demiarch")
        os.makedirs(cache_dir, exist_ok=True)
        with open(os.path.join(cache_dir, "updates.cache"), "w", encoding="utf-8") as fh:
            # Old on purpose: without cache-only mode, show would start a background refresh.
            fh.write("pacman=3\naur=1\nrelease=2\nrelease_tag=v0.1.32\nrelease_state=behind\n"
                     "checked=1000\nttl=2400\n")
        demiarch = os.path.join(bindir, "demiarch-mock")
        mocks = {
            "hyprctl": "#!/usr/bin/env bash\n"
                       'if [[ "$*" == "monitors all -j" || "$*" == "monitors -j" ]]; then\n'
                       f'  cat "{monitors}"\n  exit 0\nfi\n'
                       f'printf \'%s\\n\' "$*" >> "{hypr_log}"\nexit 0\n',
            "curl": f"#!/usr/bin/env bash\necho curl >> \"{net_log}\"\nexit 1\n",
            "checkupdates": f"#!/usr/bin/env bash\necho checkupdates >> \"{net_log}\"\nexit 2\n",
            "demiarch-mock": "#!/usr/bin/env bash\n"
                             'if [[ "$1" == channel && "$2" == status ]]; then\n'
                             '  echo "Update channel: staging (staging branch)"\n  exit 0\nfi\n'
                             'if [[ "$1" == auto-update ]]; then\n'
                             '  printf \'{"auto_update": "on", "default": "off", "timer": "enabled",'
                             ' "schedule": "weekly fri 03:30", "last": "none"}\\n\'\n  exit 0\nfi\n'
                             f'echo "$*" >> "{launch_log}"\nexit 0\n',
        }
        for name in ("xrdb",):
            mocks[name] = "#!/usr/bin/env bash\ncat > /dev/null\n"
        for name, body in mocks.items():
            path = os.path.join(bindir, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.env["DEMIARCH_COMMAND"] = demiarch
        self.env["DEMIARCH_STATE_FILE"] = state
        self.env["DEMIARCH_DISPLAY_CONFIRM_SECONDS"] = "60"
        self.launch_log = launch_log

    def xvfb(self, *args):
        return ["xvfb-run", "-a", "-s", "-screen 0 1280x960x24", *args]

    def test_window_embeds_pilots_caches_pages_and_cleans_up(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        self.add_part3_mocks()
        helper = os.path.join(self.tmp, "gui_check.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(GUI_CHILD)
        res = subprocess.run(self.xvfb(sys.executable, helper, HYPR), env=self.env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("gui ok", res.stdout)

    def test_part5_hyprland_options_and_advanced(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        self.add_part3_mocks()
        self.add_part4_mocks()
        helper = os.path.join(self.tmp, "part5_check.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(PART5_CHILD)
        res = subprocess.run(self.xvfb(sys.executable, helper, HYPR), env=self.env,
                             capture_output=True, text=True, timeout=240)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("part5 ok", res.stdout)

    def test_part6_global_search_and_jump(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        self.add_part3_mocks()
        self.add_part4_mocks()
        helper = os.path.join(self.tmp, "part6_check.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(PART6_CHILD)
        res = subprocess.run(self.xvfb(sys.executable, helper, HYPR), env=self.env,
                             capture_output=True, text=True, timeout=240)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("part6 ok", res.stdout)

    def test_part6_command_line_jumps_to_a_setting(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        self.add_part3_mocks()
        self.add_part4_mocks()
        helper = os.path.join(self.tmp, "part6_cli_check.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(PART6_CLI)
        res = subprocess.run(self.xvfb(sys.executable, helper, HYPR), env=self.env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("part6 cli ok", res.stdout)

    def test_standalone_pilots_open_their_own_window(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        for script, dump in (("notifications-settings.py", "--dump"), ("bar-settings.py", "--dump")):
            res = subprocess.run([sys.executable, os.path.join(HYPR, script), dump], env=self.env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, script + res.stderr)

    def test_part4_displays_and_updates_pages(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        self.add_part4_mocks()
        helper = os.path.join(self.tmp, "part4_check.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(PART4_CHILD)
        res = subprocess.run(self.xvfb(sys.executable, helper, HYPR), env=self.env,
                             capture_output=True, text=True, timeout=180)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("part4 ok", res.stdout)

    def test_open_updater_runs_the_existing_updater(self):
        """settings.sh launch update, which the Open Updater button runs, starts updater.sh."""
        self.add_part4_mocks()
        shared = os.path.join(self.tmp, "shared")
        shutil.copytree(os.path.dirname(HYPR), shared, ignore=shutil.ignore_patterns("__pycache__"))
        hypr = os.path.join(shared, "hypr")
        marker = os.path.join(self.tmp, "updater-started")
        with open(os.path.join(hypr, "updater.sh"), "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\necho started > " + marker + "\n")
        res = subprocess.run(["bash", os.path.join(hypr, "settings.sh"), "launch", "update"],
                             env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.exists(marker), "updater.sh was not started")

    def test_updates_dump_reads_the_cache_without_network(self):
        self.add_part4_mocks()
        res = subprocess.run([sys.executable, os.path.join(HYPR, "updates-settings.py"), "--dump"],
                             env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["status"]["version"], "0.1.30")
        self.assertTrue(data["status"]["available"])
        self.assertEqual(data["channel"]["current"], "staging")
        self.assertEqual(data["schedule"]["schedule"], "weekly fri 03:30")
        self.assertFalse(os.path.exists(self.env["NET_LOG_661"]))

    def wait_page(self, want, timeout=5):
        deadline = time.monotonic() + timeout
        seen = ""
        while time.monotonic() < deadline:
            try:
                with open(self.page_file, encoding="utf-8") as fh:
                    seen = fh.read().strip()
            except OSError:
                seen = ""
            if seen == want:
                break
            time.sleep(0.1)
        return seen

    def test_single_instance_forwards_to_the_open_window(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        sock = os.path.join(self.env["XDG_RUNTIME_DIR"], f"demiarch-settings-window-{os.getuid()}.sock")
        self.page_file = os.path.join(self.tmp, "page")
        self.env["DEMIARCH_SETTINGS_WINDOW_PAGE_FILE"] = self.page_file
        first = subprocess.Popen(self.xvfb(sys.executable, WINDOW), env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 start_new_session=True)
        try:
            deadline = time.monotonic() + 20
            while not os.path.exists(sock) and time.monotonic() < deadline and first.poll() is None:
                time.sleep(0.05)
            self.assertTrue(os.path.exists(sock), "the first window did not create its socket")
            second = subprocess.run(["bash", SETTINGS, "window", "bar"], env=self.env,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(second.returncode, 0, second.stderr)
            time.sleep(0.5)
            self.assertIsNone(first.poll(), "the first window exited")
            self.assertEqual(self.wait_page("bar"), "bar", "the second start did not switch the page")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(2)
                client.connect(sock)
                client.sendall(b"show notifications\n")
            time.sleep(0.3)
            self.assertIsNone(first.poll(), "forwarding stopped the window")
            self.assertEqual(self.wait_page("notifications"), "notifications")
            unknown = subprocess.run([sys.executable, WINDOW, "nope"], env=self.env,
                                     capture_output=True, text=True, timeout=20)
            self.assertNotEqual(unknown.returncode, 0)
        finally:
            # xvfb-run does not pass SIGTERM on, so signal the window in its own session.
            listing = subprocess.run(["ps", "-s", str(first.pid), "-o", "pid=,args="],
                                     capture_output=True, text=True).stdout.splitlines()
            found = [line.split()[0] for line in listing
                     if "xvfb-run" not in line and "/python" in line
                     and line.rstrip().endswith("/settings-window.py")]
            self.assertEqual(len(found), 1, found)
            os.kill(int(found[0]), 15)
            try:
                first.wait(timeout=10)
            except subprocess.TimeoutExpired:
                first.kill()
                first.wait()
        deadline = time.monotonic() + 5
        while os.path.exists(sock) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(os.path.exists(sock), "the socket stayed after the window closed")
        log = first.stderr.read()
        first.stdout.close()
        first.stderr.close()
        self.assertNotIn("Traceback", log)


    def test_second_open_raises_and_focuses_the_existing_window(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        sock = os.path.join(self.env["XDG_RUNTIME_DIR"], f"demiarch-settings-window-{os.getuid()}.sock")
        self.page_file = os.path.join(self.tmp, "page")
        present_file = os.path.join(self.tmp, "present")
        log = os.path.join(self.tmp, "hyprctl.log")
        clients = os.path.join(self.tmp, "clients.json")
        self.env["DEMIARCH_SETTINGS_WINDOW_PAGE_FILE"] = self.page_file
        self.env["DEMIARCH_SETTINGS_WINDOW_PRESENT_FILE"] = present_file
        self.env["HYPRCTL_LOG"] = log
        self.env["HYPRCTL_CLIENTS"] = clients
        mock = os.path.join(self.tmp, "bin", "hyprctl")
        with open(mock, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                "printf '%s\\n' \"$*\" >> \"$HYPRCTL_LOG\"\n"
                "if [[ $1 == clients ]]; then cat \"$HYPRCTL_CLIENTS\"; fi\n"
                "exit 0\n"
            )
        os.chmod(mock, 0o755)
        first = subprocess.Popen(self.xvfb(sys.executable, WINDOW), env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 start_new_session=True)
        try:
            deadline = time.monotonic() + 20
            while not os.path.exists(sock) and time.monotonic() < deadline and first.poll() is None:
                time.sleep(0.05)
            self.assertTrue(os.path.exists(sock), "the first window did not create its socket")
            deadline = time.monotonic() + 10
            while not os.path.exists(self.page_file) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(os.path.exists(self.page_file), "the first window did not record its page")
            listing = subprocess.run(["ps", "-s", str(first.pid), "-o", "pid=,args="],
                                     capture_output=True, text=True).stdout.splitlines()
            found = [line.split()[0] for line in listing
                     if "xvfb-run" not in line and "/python" in line
                     and line.rstrip().endswith("/settings-window.py")]
            self.assertEqual(len(found), 1, found)
            pid = int(found[0])
            with open(clients, "w", encoding="utf-8") as fh:
                json.dump([
                    {"address": "0xterm", "pid": 1, "title": "~", "class": "com.mitchellh.ghostty",
                     "tags": [], "workspace": {"name": "1"}},
                    {"address": "0xsettings", "pid": pid, "title": "Settings", "class": "org.demiarch.float",
                     "tags": [], "workspace": {"name": "2"}},
                ], fh)

            def focuses():
                try:
                    with open(log, encoding="utf-8") as fh:
                        return fh.read()
                except OSError:
                    return ""

            def presents():
                try:
                    with open(present_file, encoding="utf-8") as fh:
                        return fh.read().count("present")
                except OSError:
                    return 0

            second = subprocess.run(["bash", SETTINGS, "window", "bar"], env=self.env,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(self.wait_page("bar"), "bar", "the second start did not switch the page")
            deadline = time.monotonic() + 5
            while "address:0xsettings" not in focuses() and time.monotonic() < deadline:
                time.sleep(0.05)
            text = focuses()
            self.assertIn('hl.dsp.focus({ window = "address:0xsettings" })', text)
            self.assertNotIn("address:0xterm", text)
            self.assertGreaterEqual(presents(), 1, "reuse did not present the window")
            before = presents()

            again = subprocess.run(["bash", SETTINGS, "window"], env=self.env,
                                   capture_output=True, text=True, timeout=20)
            self.assertEqual(again.returncode, 0, again.stderr)
            deadline = time.monotonic() + 5
            while presents() <= before and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertGreater(presents(), before, "a second open without a page did not present")
            time.sleep(0.3)
            self.assertEqual(self.wait_page("bar"), "bar", "a second open without a page changed the page")
            self.assertGreaterEqual(focuses().count("address:0xsettings"), 2)
            self.assertIsNone(first.poll(), "reuse stopped the window")
        finally:
            listing = subprocess.run(["ps", "-s", str(first.pid), "-o", "pid=,args="],
                                     capture_output=True, text=True).stdout.splitlines()
            found = [line.split()[0] for line in listing
                     if "xvfb-run" not in line and "/python" in line
                     and line.rstrip().endswith("/settings-window.py")]
            if found:
                os.kill(int(found[0]), 15)
            try:
                first.wait(timeout=10)
            except subprocess.TimeoutExpired:
                first.kill()
                first.wait()
            first.stdout.close()
            first.stderr.close()


    def test_v0133_clamping_updates_refresh_and_displays_close(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        self.add_part3_mocks()
        self.add_part4_mocks()
        # Fake 1280x720 focused monitor with 36px top + 36px bottom bars.
        self.env["HYPRLAND_INSTANCE_SIGNATURE"] = "test-v0133"
        monitors = os.path.join(self.tmp, "monitors.json")
        with open(monitors, "w", encoding="utf-8") as fh:
            fh.write(json.dumps([
                {"name": "DP-1", "description": "Test 720p", "make": "Test", "model": "720p",
                 "serial": "T1", "width": 1280, "height": 720, "refreshRate": 60.0, "x": 0, "y": 0,
                 "scale": 1.0, "transform": 0, "disabled": False, "focused": True, "vrr": False,
                 "reserved": [0, 36, 0, 36], "currentFormat": "XRGB8888",
                 "availableModes": ["1280x720@60.00Hz", "1024x768@60.00Hz"]},
            ]))
        hyprctl = os.path.join(self.tmp, "bin", "hyprctl")
        with open(hyprctl, encoding="utf-8") as fh:
            mock = fh.read()
        mock = mock.replace('if [[ "$*" == "monitors all -j"',
                            'if [[ "$*" == "-j monitors" || "$*" == "monitors all -j"')
        with open(hyprctl, "w", encoding="utf-8") as fh:
            fh.write(mock)
        helper = os.path.join(self.tmp, "v0133_check.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(V0133_CHILD)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", sys.executable, helper, HYPR],
            env=self.env, capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("v0133 ok", res.stdout)

    def test_v0133_r2_1024x768_wallpaper_header_and_displays_scroll(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        self.add_part3_mocks()
        self.add_part4_mocks()
        self.env["HYPRLAND_INSTANCE_SIGNATURE"] = "test-v0133-r2"
        monitors = os.path.join(self.tmp, "monitors.json")
        with open(monitors, "w", encoding="utf-8") as fh:
            fh.write(json.dumps([
                {"name": "DP-1", "description": "Test 1024", "make": "Test", "model": "1024",
                 "serial": "T2", "width": 1024, "height": 768, "refreshRate": 60.0, "x": 0, "y": 0,
                 "scale": 1.0, "transform": 0, "disabled": False, "focused": True, "vrr": False,
                 "reserved": [0, 36, 0, 36], "currentFormat": "XRGB8888",
                 "availableModes": ["1024x768@60.00Hz"]},
            ]))
        hyprctl = os.path.join(self.tmp, "bin", "hyprctl")
        with open(hyprctl, encoding="utf-8") as fh:
            mock = fh.read()
        mock = mock.replace('if [[ "$*" == "monitors all -j"',
                            'if [[ "$*" == "-j monitors" || "$*" == "monitors all -j"')
        with open(hyprctl, "w", encoding="utf-8") as fh:
            fh.write(mock)
        helper = os.path.join(self.tmp, "v0133_r2_check.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(V0133_R2_CHILD)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1024x768x24", sys.executable, helper, HYPR],
            env=self.env, capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("v0133 r2 ok", res.stdout)


V0133_R2_CHILD = r"""
import importlib.machinery, importlib.util, os, sys, time
hypr_dir = sys.argv[1]
sys.path.insert(0, hypr_dir)
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
import demiarch_gtk as dg
dg.init()

def pump(seconds=0.15):
    end = time.monotonic() + seconds
    while True:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if time.monotonic() >= end:
            break
        time.sleep(0.01)

def walk(w):
    yield w
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            yield from walk(c)

loader = importlib.machinery.SourceFileLoader("sw_r2", os.path.join(hypr_dir, "settings-window.py"))
spec = importlib.util.spec_from_loader("sw_r2", loader)
sw = importlib.util.module_from_spec(spec)
sys.modules["sw_r2"] = sw
loader.exec_module(sw)

os.makedirs(os.path.join(os.environ["HOME"], "Pictures", "Wallpapers"), exist_ok=True)
shell = sw.SettingsShell(dg, Gtk, GLib, "wallpaper")
shell.win.show_all()
pump(0.2)
wsz = shell.win.get_size()
wp_host = shell.pages["wallpaper"][0]
buttons = [b for b in walk(wp_host.header) if isinstance(b, Gtk.Button) and b.get_visible()]
assert len(buttons) >= 4, buttons
for btn in buttons:
    right = btn.translate_coordinates(shell.win, btn.get_allocated_width(), 0)
    assert right is not None and right[0] <= wsz.width, (btn.get_label(), right, wsz.width)

shell.show_page("displays")
pump(0.2)
d_host = shell.pages["displays"][0]
scrolls = [w for w in walk(d_host.content) if isinstance(w, Gtk.ScrolledWindow)]
assert scrolls, "Displays page missing ScrolledWindow"
scroll_h = scrolls[0].get_allocated_height()
assert scroll_h >= 250, f"Displays embedded scroll area too short: {scroll_h}px"

# Every Settings page fits inside the window width at 1024x768 (no child overflows right edge).
overflows = []
for _cat, (pid, _title, _ids, _sch) in sw.pages():
    shell.show_page(pid)
    pump(0.1)
    page_w = shell.pages[pid][0]
    win_w = shell.win.get_size().width
    for child in walk(page_w):
        if not (child.get_visible() and child.get_mapped()):
            continue
        alloc = child.get_allocation()
        if alloc.width <= 1:
            continue
        right = child.translate_coordinates(shell.win, alloc.width, 0)
        if right is not None and right[0] > win_w + 1:
            overflows.append((pid, type(child).__name__, right[0], win_w))
            break
assert not overflows, f"Settings pages overflow 1024x768 window width: {overflows}"

shell.win.destroy()
pump(0.05)
print("v0133 r2 ok")
"""


V0133_CHILD = r"""
import importlib.machinery, importlib.util, os, shutil, subprocess, sys, time
hypr_dir = sys.argv[1]
sys.path.insert(0, hypr_dir)
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, GdkPixbuf, Gtk
import demiarch_gtk as dg
dg.init()

def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(hypr_dir, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

def pump(seconds=0.05):
    end = time.monotonic() + seconds
    while True:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if time.monotonic() >= end:
            break
        time.sleep(0.01)

placed = []
orig_prepare = dg.prepare_settings_placement
def fake_prepare(title):
    placed.append(title)
    return orig_prepare(title)
dg.prepare_settings_placement = fake_prepare

def assert_centred(win, oversized=False):
    sz = win.get_size()
    title = win.get_title()
    width, height = (1641, 936) if oversized else (sz.width, sz.height)
    gx, gy, gw, gh = dg.settings_window_geometry(dg._hypr_focused_monitor(), width, height)
    w, h = min(width, 1264), min(height, 632)
    expected = [(1280 - w) // 2, 36 + (648 - h) // 2, w, h]
    assert [gx, gy, gw, gh] == expected, ((gx, gy, gw, gh), expected)
    lua = shutil.which("lua") or shutil.which("lua5.4")
    if lua:
        script = None
        real = subprocess.run
        def capture(args, *a, **kw):
            nonlocal script
            if args[:2] == ["hyprctl", "eval"]:
                script = args[2]
                return subprocess.CompletedProcess(args, 0, "", "")
            return real(args, *a, **kw)
        subprocess.run = capture
        try:
            orig_prepare(title)
        finally:
            subprocess.run = real
        assert script
        harness = '''
local handler
hl = {
 on = function(name, fn) handler = fn; return {remove=function() end} end,
 timer = function() end,
 dispatch = function(d)
   if d.kind == "resize" then ww, wh = d.x, d.y else wx, wy = d.x, d.y end
 end,
 dsp = {window = {
   resize = function(t) t.kind="resize"; return t end,
   move = function(t) t.kind="move"; return t end,
 }}
}
''' + f'''
ww, wh = {width}, {height}
''' + script + f'''
local m = {{x=0, y=0, size={{width=1280, height=720}}, scale=1, transform=0,
 reserved={{left=0, top=36, right=0, bottom=36}}}}
handler({{pid={os.getpid()}, class="org.demiarch.float", initial_title={json_title(title)},
 title={json_title(title)}, monitor=m, floating=true, size={{x=ww,y=wh}}, address="1"}})
print(wx, wy, ww, wh)
'''
        out = subprocess.run([lua, "-"], input=harness, capture_output=True, text=True, check=True).stdout
        actual = [int(float(v)) for v in out.split()]
        assert actual == expected, (title, actual, expected)

def json_title(title):
    return '"' + title + '"'

# 1. Empty Wallpaper Manager standalone: wrapped empty label, clamped & centred on 1280x720.
empty_dir = os.path.join(os.environ["HOME"], "Pictures", "Wallpapers")
os.makedirs(empty_dir, exist_ok=True)
mon = dg._hypr_focused_monitor()
assert mon is not None and mon["width"] == 1280 and mon["height"] == 720, mon
gx, gy, max_w, max_h = dg.settings_window_geometry(mon, 10**6, 10**6)
assert max_w == 1280 - 2 * dg.SETTINGS_WINDOW_MARGIN, max_w
assert max_h == (720 - 72) - 2 * dg.SETTINGS_WINDOW_MARGIN, max_h

wm = load("wm_v0133", "wallpaper-manager.py")
gallery = wm.Gallery(dg, Gtk, GLib, GdkPixbuf, empty_dir)
gallery.show_all()
pump(0.1)
wsz = gallery.win.get_size()
assert wsz.width <= max_w and wsz.height <= max_h, (wsz.width, wsz.height, max_w, max_h)
assert "Wallpaper Manager" in placed, placed
assert_centred(gallery.win)
assert_centred(gallery.win, oversized=True)
empty_labels = []
def find_empty(w):
    if isinstance(w, Gtk.Label) and "No wallpapers yet" in w.get_text():
        empty_labels.append(w)
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            find_empty(c)
find_empty(gallery.win)
assert empty_labels and empty_labels[0].get_line_wrap(), empty_labels
gallery.win.destroy()
pump(0.05)

# 2. Settings window: clamped & centred on startup and across every page without growing.
placed.clear()
sw = load("sw_v0133", "settings-window.py")
shell = sw.SettingsShell(dg, Gtk, GLib, None)
shell.win.show_all()
pump(0.1)
assert "Settings" in placed, placed
assert_centred(shell.win)
assert_centred(shell.win, oversized=True)
for _cat, (pid, _t, _ids, _sch) in sw.pages():
    shell.show_page(pid)
    pump(0.05)
    sz = shell.win.get_size()
    assert sz.width <= max_w and sz.height <= max_h, (pid, sz.width, sz.height, max_w, max_h)

# 3. Updates page builds and handles on_refresh without crashing.
shell.show_page("updates")
pump(0.05)
upd_ctl = shell.pages["updates"][1]
assert upd_ctl is not None and hasattr(upd_ctl, "on_refresh"), upd_ctl
upd_ctl.on_refresh()
pump(0.1)

upd_ctl.version_label.set_text("")
upd_ctl.on_refresh()
assert upd_ctl.version_label.get_text() == "0.1.30", upd_ctl.version_label.get_text()

# Every initial page uses the same placement.
for page in ("displays", "wallpaper", "updates", "shortcuts"):
    placed.clear()
    other = sw.SettingsShell(dg, Gtk, GLib, page)
    other.win.show_all()
    pump(0.05)
    assert "Settings" in placed, (page, placed)
    osz = other.win.get_size()
    assert osz.width <= max_w and osz.height <= max_h, (page, osz.width, osz.height)
    assert_centred(other.win)
    other.win.destroy()
    pump(0.05)

# Content added after a page loads cannot grow the window past the monitor.
extra = Gtk.Box()
extra.set_size_request(1641, 936)
shell.show_page("shortcuts")
fallback = shell.pages["shortcuts"][0]
fallback_content = fallback.get_child().get_child()
fallback_content.pack_start(extra, False, False, 0)
extra.show_all()
pump(0.1)
sz = shell.win.get_size()
assert sz.width <= max_w and sz.height <= max_h, ("dynamic growth", sz.width, sz.height)
fallback_content.remove(extra)

# 4. Displays unconfirmed change: closing Settings reverts immediately and closes the window.
shell.show_page("displays")
pump(0.1)
disp_ctl = shell.pages["displays"][1]
disp_ctl.draft["DP-1"]["scale"] = 1.5
disp_ctl.on_apply(None)
pump(0.05)
popup = disp_ctl._confirm_popup
assert disp_ctl._tx is not None and popup is not None, "preview did not start"
assert popup.get_transient_for() is shell.win
assert not popup.get_modal(), "embedded confirm dialog must not block closing Settings"
if os.path.exists(os.environ["HYPR_LOG_661"]):
    os.remove(os.environ["HYPR_LOG_661"])
destroyed = []
shell.win.connect("destroy", lambda *_: destroyed.append(True))
shell.win.close()
pump(0.1)
assert destroyed, "Settings window did not close"
assert disp_ctl._tx is None, "closing Settings did not revert pending Displays change"
assert disp_ctl._countdown_id is None
assert disp_ctl._confirm_popup is None and not popup.get_visible()
with open(os.environ["HYPR_LOG_661"], encoding="utf-8") as fh:
    calls = fh.read()
assert 'output = "DP-1"' in calls and "scale = 1," in calls, calls
print("v0133 ok")
"""


class Part7SwitchoverTests(unittest.TestCase):
    """Part 7 of 7 for #661: every Settings entry point opens the combined window."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-661-switch-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = isolated_env(self.tmp)
        self.env.pop("DISPLAY", None)
        shared = os.path.join(self.tmp, "shared")
        self.hypr = os.path.join(shared, "hypr")
        os.makedirs(self.hypr)
        shutil.copytree(REGISTRY, os.path.join(shared, "settings-apps"))
        # Actual copies: the scripts resolve symlinks to find the files beside them.
        for name in os.listdir(HYPR):
            src = os.path.join(HYPR, name)
            if os.path.isfile(src):
                if name.endswith(".sh"):
                    shutil.copy2(src, os.path.join(self.hypr, name))
                else:
                    os.symlink(src, os.path.join(self.hypr, name))
        sheet = os.path.join(self.hypr, "cheatsheet.txt")
        if os.path.lexists(sheet):
            os.unlink(sheet)
        self.log = os.path.join(self.tmp, "calls.jsonl")
        self.env["CALLS_661"] = self.log
        self.env["DEMIARCH_ROFI_ANCHOR"] = "southeast"
        bindir = os.path.join(self.tmp, "bin")
        recorder = (
            "#!" + sys.executable + "\n"
            "import json, os, sys\n"
            "with open(os.environ['CALLS_661'], 'a') as fh:\n"
            "    fh.write(json.dumps({'cmd': os.path.basename(sys.argv[0]), 'args': sys.argv[1:],\n"
            "                         'anchor': os.environ.get('DEMIARCH_ROFI_ANCHOR', '')}) + '\\n')\n"
        )
        for path in (os.path.join(bindir, "python3"), os.path.join(bindir, "ghostty")):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(recorder)
            os.chmod(path, 0o755)
        for name in ("updater.sh", "app-open.sh", "wallpaper.sh"):
            path = os.path.join(self.hypr, name)
            os.unlink(path)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(recorder)
            os.chmod(path, 0o755)
        with open(os.path.join(self.hypr, "cheatsheet.txt"), "w", encoding="utf-8") as fh:
            fh.write("keys\n")

    def run_cmd(self, script, *args, check=True):
        if os.path.exists(self.log):
            os.unlink(self.log)
        res = subprocess.run(["bash", os.path.join(self.hypr, script), *args], env=self.env,
                             capture_output=True, text=True, timeout=20)
        calls = []
        if os.path.exists(self.log):
            with open(self.log, encoding="utf-8") as fh:
                calls = [json.loads(line) for line in fh if line.strip()]
        calls = [c for c in calls if c["cmd"] != "wallpaper.sh"]
        if check:
            self.assertEqual(res.returncode, 0, (script, args, res.stdout, res.stderr))
        return calls

    def window(self, *args):
        return [{"cmd": "python3", "args": [os.path.join(self.hypr, "settings-window.py"), *args],
                 "anchor": ""}]

    def test_hub_and_older_hub_commands_open_the_window(self):
        for args in ((), ("hub",), ("window",), ("--anchor", "northwest"),
                     ("--corner", "top-left"), ("--anchor=northwest",)):
            with self.subTest(args=args):
                self.assertEqual(self.run_cmd("settings.sh", *args), self.window())

    def test_shortcut_bar_and_cheatsheets_point_to_the_window(self):
        with open(os.path.join(HYPR, "binds.lua"), encoding="utf-8") as fh:
            binds = fh.read()
        self.assertIn('hl.bind("SUPER + CTRL + SPACE", hl.dsp.exec_cmd(hypr .. "settings.sh window"))',
                      binds)
        with open(os.path.join(HYPR, "demiarch-bar.py"), encoding="utf-8") as fh:
            bar = fh.read()
        self.assertIn('[os.path.join(config_home(), "hypr", "settings.sh"), "window"]', bar)
        for name in ("sound", "network-manager", "bluetooth"):
            compact = "".join(bar.split())
            script = 'os.path.join(config_home(),"hypr","%s.sh")' % name
            choices = ['[%s,"--anchor","southeast"]' % script,
                       '[%s,"--anchor","southeast",]' % script]
            self.assertTrue(any(choice in compact for choice in choices), name)
        for mode in ("floating", "tiling"):
            path = os.path.join(REPO, "desktops", mode, "cheatsheet.txt")
            with open(path, encoding="utf-8") as fh:
                self.assertRegex(fh.read(), r"(?m)^\s*Super \+ Ctrl \+ Space\s+open Settings\s*$")

    def test_launch_forwards_every_registered_panel(self):
        sw = load("settings_window_661_switch", "settings-window.py")
        forwarded = set()
        for _category, (_page, _title, ids, _schema) in sw.pages():
            for ident in ids:
                if ident in ("update", "keys"):
                    continue
                with self.subTest(ident=ident):
                    self.assertEqual(self.run_cmd("settings.sh", "launch", ident), self.window(ident))
                    forwarded.add(ident)
        self.assertEqual(forwarded, set(registered_ids()) - {"update", "keys"})
        self.assertEqual(
            self.run_cmd("settings.sh", "launch", "cursor", "--setting", "cursor:invisible"),
            self.window("cursor", "--setting", "cursor:invisible"))

    def test_updater_cheatsheet_and_custom_entries_keep_their_actions(self):
        self.assertEqual(self.run_cmd("settings.sh", "launch", "update"),
                         [{"cmd": "updater.sh", "args": [], "anchor": ""}])
        keys = self.run_cmd("settings.sh", "launch", "keys")
        self.assertEqual(keys, [{
            "cmd": "app-open.sh",
            "args": ["terminal", "--class=org.demiarch.float", "-e", "less",
                     os.path.join(self.hypr, "cheatsheet.txt")],
            "anchor": "southeast"}])
        self.assertEqual(self.run_cmd("settings.sh", "window", "update"), self.window("update"))

        with open(os.path.join(os.path.dirname(self.hypr), "settings-apps", "demiarch-custom-tool.desktop"),
                  "w", encoding="utf-8") as fh:
            fh.write("[Desktop Entry]\nType=Application\nName=Custom\nX-demiArch-Action=updater.sh custom\n")
        self.assertEqual(self.run_cmd("settings.sh", "launch", "custom-tool"),
                         [{"cmd": "updater.sh", "args": ["custom"], "anchor": ""}])

    def test_panel_defaults_forward_and_cli_commands_are_unchanged(self):
        panels = (
            ("apps.sh", [], "apps", "apps-settings.py", ["--dump"]),
            ("bar.sh", ["settings"], "bar", "bar-settings.py", ["settings", "--dump"]),
            ("cursor.sh", [], "cursor", "cursor-settings.py", ["status"]),
            ("display.sh", [], "displays", "displays.py", ["list"]),
            ("hyprland-settings.sh", [], "windows", "hyprland-settings.py", ["list"]),
            ("keyboard.sh", [], "keyboard", "caps-super-swap.py", ["status"]),
            ("ly-settings.sh", [], "login", "ly-settings.py", ["status"]),
            ("notifications.sh", [], "notifications", "notifications-settings.py", ["--dump"]),
            ("screensaver.sh", ["settings"], "screensaver", None, ["status"]),
            ("startup.sh", [], "startup", None, ["status"]),
            ("wallpaper-manager.sh", [], "wallpaper", None, ["list"]),
            ("windows.sh", [], "windows", "windows-settings.py", ["--dump"]),
        )
        for script, gui, page, original, cli in panels:
            with self.subTest(script=script):
                self.assertEqual(self.run_cmd(script, *gui), self.window(page))
                calls = self.run_cmd(script, *cli)
                self.assertFalse(
                    any(c["args"][:1] == [os.path.join(self.hypr, "settings-window.py")] for c in calls),
                    (script, cli, calls))
                if original:
                    expected = cli[1:] if script == "bar.sh" else cli
                    if script in ("notifications.sh", "windows.sh"):
                        expected = ["--dump"]
                    self.assertEqual(len(calls), 1, (script, cli, calls))
                    self.assertEqual(calls[0]["args"], [os.path.join(self.hypr, original), *expected])
        self.assertEqual(self.run_cmd("titlebars.sh"),
                         self.window("windows", "--setting", "windows/title-bars"))
        res = subprocess.run(["bash", os.path.join(self.hypr, "titlebars.sh"), "current"],
                             env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(res.stdout.strip())

    def test_direct_sound_network_and_bluetooth_keep_their_corner_popups(self):
        for script, module in (("sound.sh", "sound.py"), ("network-manager.sh", "network-manager.py"),
                               ("bluetooth.sh", "bluetooth.py")):
            with self.subTest(script=script):
                calls = self.run_cmd(script, "--anchor", "southeast")
                self.assertTrue(calls, script)
                self.assertEqual(calls[-1]["args"],
                                 [os.path.join(self.hypr, module), "--anchor", "southeast"])


MOCK_HYPRCTL = r'''#!/usr/bin/env bash
set -u
if [[ ${1:-} == -j ]]; then shift; fi
case ${1:-} in
  clients) cat "$MOCK/clients.json" ;;
  monitors) echo '[{"id":0,"name":"DP-1","activeWorkspace":{"name":"3","id":3}}]' ;;
  activeworkspace) echo '{"name":"3","id":3}' ;;
  activewindow) echo '{}' ;;
  cursorpos) echo '{"x":40,"y":50}' ;;
  getoption) echo "no such option" ;;
  dispatch)
    shift; d=$*
    echo "$d" >> "$MOCK/log"
    python3 - "$MOCK" "$d" <<'PY'
import json, re, sys
m, d = sys.argv[1], sys.argv[2]
path = m + "/clients.json"
cl = json.load(open(path))
t = re.search(r'window\.tag\(\{ window = "address:(0x[0-9a-fA-F]+)", tag = "([-+])([^"]+)"', d)
if t:
    for c in cl:
        if c["address"] == t.group(1):
            tags = c.setdefault("tags", [])
            if t.group(2) == "+":
                if t.group(3) not in tags: tags.append(t.group(3))
            elif t.group(3) in tags:
                tags.remove(t.group(3))
json.dump(cl, open(path, "w"))
PY
    ;;
esac
'''

class MinimizedRestoreTests(unittest.TestCase):
    def test_reopening_minimized_settings_skips_the_restore_animation(self):
        with open(WINDOW, encoding="utf-8") as fh:
            source = fh.read()
        start = source.index("def focus_in_hyprland")
        end = source.index("def record_page", start)
        body = source[start:end]
        self.assertIn('env["DEMIARCH_MAGIC_LAMP"] = "0"', body)
        self.assertNotIn("sleep", body)

        window = load("settings_window_restore_706", "settings-window.py")
        with tempfile.TemporaryDirectory(prefix="settings-restore-") as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            home = root / "home"
            runtime = root / "run"
            state = root / "state"
            mock = root / "mock"
            for path in (bindir, home / ".config/hypr", runtime, state, mock):
                path.mkdir(parents=True)
            clients = mock / "clients.json"
            lamp_log = mock / "lamp.log"
            clients.write_text(json.dumps([{
                "address": "0xa",
                "pid": os.getpid(),
                "title": "Settings",
                "workspace": {"id": 3, "name": "3"},
                "tags": ["demiarch-minimized"],
                "focusHistoryID": 1,
                "at": [100, 100],
                "size": [800, 600],
                "floating": True,
            }]))
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(MOCK_HYPRCTL)
            hyprctl.chmod(0o755)
            lamp = bindir / "slow-lamp"
            lamp.write_text('#!/usr/bin/env bash\necho stub >> "$MOCK/lamp.log"\nsleep 4\n')
            lamp.chmod(0o755)

            class Win:
                def get_title(self):
                    return "Settings"

            shell = window.SettingsShell.__new__(window.SettingsShell)
            shell.win = Win()
            env = {
                "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_STATE_HOME": str(state),
                "XDG_RUNTIME_DIR": str(runtime),
                "MOCK": str(mock),
                "WAYLAND_DISPLAY": "wayland-test",
                "DEMIARCH_MAGIC_LAMP": "1",
                "DEMIARCH_MAGIC_LAMP_BIN": str(lamp),
            }
            old = os.environ.copy()
            os.environ.update(env)
            try:
                started = time.monotonic()
                shell.focus_in_hyprland()
                elapsed = time.monotonic() - started
            finally:
                os.environ.clear()
                os.environ.update(old)
            tags = json.loads(clients.read_text())[0].get("tags") or []
            self.assertLess(elapsed, 1.0, "minimized Settings restore took %.3fs" % elapsed)
            self.assertNotIn("demiarch-minimized", tags)
            self.assertFalse(lamp_log.exists() and lamp_log.read_text().strip())


if __name__ == "__main__":
    unittest.main()
