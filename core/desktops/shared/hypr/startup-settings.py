#!/usr/bin/env python3
"""Startup settings: a native GTK3 window (demiArch #162).

Choose which apps launch when the Hyprland session starts, which workspace each one opens
on, which workspace the session starts on, and how many workspaces are displayed by default.
Every change goes through startup.sh, so the window and the command line behave the same.

  startup-settings.py          the settings window
  startup-settings.py --dump   print the current settings as JSON (tests, no display needed)
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "startup.sh")

WORKSPACES = ("current",) + tuple(str(n) for n in range(1, 11))
WORKSPACE_NUMS = tuple(str(n) for n in range(1, 11))
DEFAULT_START_WORKSPACE = 3
DEFAULT_WORKSPACE_COUNT = 5


def run_script(args):
    return subprocess.run(["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30)


def read_int_setting(cmd, default):
    res = run_script([cmd])
    text = res.stdout.strip()
    if text.isdigit() and 1 <= int(text) <= 10:
        return int(text)
    return default


def read_start_workspace():
    return read_int_setting("start-workspace", DEFAULT_START_WORKSPACE)


def read_workspace_count():
    return read_int_setting("workspace-count", DEFAULT_WORKSPACE_COUNT)


def read_items():
    """The saved items as a list of dicts."""
    res = run_script(["list"])
    items = []
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        item_id, enabled, workspace, name, command = parts[0], parts[1], parts[2], parts[3], parts[4]
        items.append({
            "id": item_id,
            "enabled": enabled == "on",
            "workspace": workspace,
            "name": name,
            "command": command,
        })
    return items


def last_action():
    return run_script(["last"]).stdout.strip() or "none"


class StartupSettings:
    def __init__(self, dg, Gtk):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        self.win = dg.SettingsWindow("Startup", 680, 640,
                                     subtitle="What launches when the Hyprland session starts")
        self.win.add_header_button("Reset to defaults", self.on_reset)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)
        self.win.content.pack_start(scroll, True, True, 0)

        hint = Gtk.Label(
            label="Each item can be turned on or off, and can open on a chosen workspace. "
                  "The session pieces (bar, notifications, wallpaper) stay as they are.",
            xalign=0)
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        box.pack_start(hint, False, False, 0)

        ws_card = self.card(box)
        ws_card.pack_start(Gtk.Label(label="Workspaces", xalign=0), False, False, 0)

        start_row = Gtk.Box(spacing=8)
        start_row.pack_start(Gtk.Label(label="Start session on", xalign=0), True, True, 0)
        self.start_ws_combo = self.number_combo(
            str(DEFAULT_START_WORKSPACE), prefix="Workspace ")
        self.start_ws_combo.connect("changed", self.on_start_workspace)
        start_row.pack_end(self.start_ws_combo, False, False, 0)
        ws_card.pack_start(start_row, False, False, 0)

        count_row = Gtk.Box(spacing=8)
        count_row.pack_start(Gtk.Label(label="Workspaces shown by default", xalign=0), True, True, 0)
        self.ws_count_combo = self.number_combo(str(DEFAULT_WORKSPACE_COUNT))
        self.ws_count_combo.connect("changed", self.on_workspace_count)
        count_row.pack_end(self.ws_count_combo, False, False, 0)
        ws_card.pack_start(count_row, False, False, 0)

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.pack_start(self.list_box, False, False, 0)

        card = self.card(box)
        card.pack_start(Gtk.Label(label="Add a startup item", xalign=0), False, False, 0)
        self.add_name = Gtk.Entry()
        self.add_name.set_placeholder_text("Name")
        self.add_command = Gtk.Entry()
        self.add_command.set_placeholder_text("Command")
        self.add_workspace = self.workspace_combo("current")
        row = Gtk.Box(spacing=8)
        row.pack_start(self.add_name, True, True, 0)
        row.pack_start(self.add_command, True, True, 0)
        row.pack_start(self.add_workspace, False, False, 0)
        add = Gtk.Button(label="Add")
        add.connect("clicked", self.on_add)
        row.pack_start(add, False, False, 0)
        card.pack_start(row, False, False, 0)

        self.reload()

    def card(self, parent):
        card = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card")
        parent.pack_start(card, False, False, 0)
        return card

    def number_combo(self, active, prefix=""):
        combo = self.Gtk.ComboBoxText()
        for n in range(1, 11):
            combo.append(str(n), f"{prefix}{n}")
        combo.set_active_id(active if active in WORKSPACE_NUMS else "1")
        return combo

    def workspace_combo(self, active):
        combo = self.Gtk.ComboBoxText()
        combo.append("current", "Current workspace")
        for n in range(1, 11):
            combo.append(str(n), f"Workspace {n}")
        combo.set_active_id(active if active in WORKSPACES else "current")
        return combo

    def clear_list(self):
        for child in list(self.list_box.get_children()):
            self.list_box.remove(child)

    def reload(self):
        self.loading = True
        self.start_ws_combo.set_active_id(str(read_start_workspace()))
        self.ws_count_combo.set_active_id(str(read_workspace_count()))
        self.clear_list()
        items = read_items()
        if not items:
            empty = self.Gtk.Label(label="No startup apps yet. Add one below.", xalign=0)
            self.dg.style(empty, "demiarch-empty")
            self.list_box.pack_start(empty, False, False, 0)
        for item in items:
            self.list_box.pack_start(self.item_card(item), False, False, 0)
        last = last_action()
        if last and last != "none":
            self.win.set_status(f"Last action: {last}")
        self.list_box.show_all()
        self.loading = False

    def item_card(self, item):
        Gtk = self.Gtk
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card")

        head = Gtk.Box(spacing=8)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.pack_start(Gtk.Label(label=item["name"], xalign=0), False, False, 0)
        cmd = Gtk.Label(label=item["command"], xalign=0)
        cmd.set_ellipsize(3)
        self.dg.style(cmd, "demiarch-empty")
        texts.pack_start(cmd, False, False, 0)
        head.pack_start(texts, True, True, 0)
        switch = Gtk.Switch()
        switch.set_valign(Gtk.Align.CENTER)
        switch.set_active(item["enabled"])
        switch.connect("state-set", self.on_enabled, item["id"])
        head.pack_end(switch, False, False, 0)
        card.pack_start(head, False, False, 0)

        row = Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label="Open on", xalign=0), False, False, 0)
        combo = self.workspace_combo(item["workspace"])
        combo.connect("changed", self.on_workspace, item["id"])
        row.pack_start(combo, False, False, 0)
        remove = Gtk.Button(label="Remove")
        remove.connect("clicked", self.on_remove, item["id"])
        row.pack_end(remove, False, False, 0)
        card.pack_start(row, False, False, 0)
        return card

    def apply(self, args, ok_text):
        res = run_script(args)
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(msg.replace("startup.sh: ", ""), error=True)
        else:
            self.win.set_status(ok_text)
        self.reload()
        return res.returncode == 0

    def on_start_workspace(self, combo):
        if self.loading:
            return
        ws = combo.get_active_id() or str(DEFAULT_START_WORKSPACE)
        self.apply(["start-workspace", ws], f"Session starts on workspace {ws}")

    def on_workspace_count(self, combo):
        if self.loading:
            return
        count = combo.get_active_id() or str(DEFAULT_WORKSPACE_COUNT)
        noun = "workspace" if count == "1" else "workspaces"
        self.apply(["workspace-count", count], f"Showing {count} {noun} by default")

    def on_enabled(self, _s, state, item_id):
        if not self.loading:
            self.apply(["enable" if state else "disable", item_id],
                       "Startup item on" if state else "Startup item off")
        return False

    def on_workspace(self, combo, item_id):
        if self.loading:
            return
        workspace = combo.get_active_id() or "current"
        label = "the current workspace" if workspace == "current" else f"workspace {workspace}"
        self.apply(["workspace", item_id, workspace], f"Opens on {label}")

    def on_remove(self, _b, item_id):
        self.apply(["remove", item_id], "Removed the startup item")

    def on_add(self, _b=None):
        name = self.add_name.get_text().strip()
        command = self.add_command.get_text().strip()
        workspace = self.add_workspace.get_active_id() or "current"
        if not name or not command:
            self.win.set_status("A name and a command are needed", error=True)
            return
        if self.apply(["add", name, command, workspace], f"Added {name}"):
            self.add_name.set_text("")
            self.add_command.set_text("")
            self.add_workspace.set_active_id("current")

    def on_reset(self, _b=None):
        self.apply(["reset"], "Back to the defaults")


def main(argv):
    if "--dump" in argv[1:]:
        print(json.dumps({
            "start_workspace": read_start_workspace(),
            "workspace_count": read_workspace_count(),
            "items": read_items(),
            "last": last_action(),
        }, indent=2))
        return 0
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import Gtk
    except (ImportError, ValueError) as err:
        print(f"startup-settings.py: GTK3 is not available ({err}); use startup.sh instead",
              file=sys.stderr)
        return 1
    dg.init()
    app = StartupSettings(dg, Gtk)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
