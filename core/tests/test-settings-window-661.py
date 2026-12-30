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
        self.assertEqual(len(before.splitlines()), 17)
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
# Only the Wallpaper page has a search field: its own local filter.
assert not any(isinstance(w, Gtk.SearchEntry) for w in widgets if not inside(w, shell.pages.get("wallpaper", (None,))[0]))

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


if __name__ == "__main__":
    unittest.main()
