#!/usr/bin/env python3
"""Startup settings: a native GTK3 window (demiArch #162).

Choose which apps launch when the Hyprland session starts, which workspace each one opens
on, which workspace the session starts on, and how many workspaces are displayed by default.
Every change goes through startup.sh, so the window and the command line behave the same.

The window has two parts (demiArch #205): Startup apps, which picks from the installed
applications (.desktop entries, like the rofi app drawer), and Startup commands, which keeps
the raw command entries. Items saved before the split have no kind and stay Startup commands.

  startup-settings.py          the settings window
  startup-settings.py --dump   print the current settings as JSON (tests, no display needed)
  startup-settings.py --apps   installed applications as DESKTOP-ID<TAB>NAME<TAB>COMMAND
  startup-settings.py --app ID one installed application as DESKTOP-ID<TAB>NAME<TAB>COMMAND
"""
import json
import os
import shlex
import shutil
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


# ─────────────────────────────────────────────── installed applications (demiArch #205) ──
# The Startup apps picker lists installed .desktop entries, like the rofi app drawer (drun).
# Hidden, NoDisplay, other-desktop and missing-program entries are left out. The launch
# command comes from the entry's Exec line, with the field codes (%U, %f, %i and so on)
# removed, so the entry's own flags are kept without guessing.

TERMINAL = "ghostty"  # the desktop terminal (binds.lua); Terminal=true entries run inside it
_terminal_prefix = None


def terminal_prefix():
    """The chosen terminal and the arguments that run a command in it (app-open.sh)."""
    global _terminal_prefix
    if _terminal_prefix is None:
        _terminal_prefix = [TERMINAL, "-e"]
        helper = os.path.join(HERE, "app-open.sh")
        if os.path.isfile(helper):
            try:
                result = subprocess.run(["bash", helper, "--print0", "terminal", "-e"],
                                        capture_output=True, timeout=5, check=False)
                if result.returncode == 0 and result.stdout:
                    _terminal_prefix = [os.fsdecode(a) for a in result.stdout.split(bytes([0]))[:-1]]
            except (OSError, subprocess.SubprocessError):
                pass
    return list(_terminal_prefix)
FIELD_CODES = set("fFuUdDnNvm")
DESKTOP_ESCAPES = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}


def application_dirs():
    """applications/ directories in desktop-entry precedence order (user first)."""
    home = os.path.expanduser("~")
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    roots = [data_home] + [d for d in data_dirs.split(":") if d]
    roots += [os.path.join(data_home, "flatpak", "exports", "share"),
              "/var/lib/flatpak/exports/share"]
    dirs = []
    for root in roots:
        path = os.path.join(root, "applications")
        if path not in dirs:
            dirs.append(path)
    return dirs


def read_desktop_entry(path):
    """The [Desktop Entry] group as a dict of raw values, or None."""
    values = {}
    in_group = False
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("["):
                    if in_group:
                        break
                    in_group = line == "[Desktop Entry]"
                    continue
                if in_group and "=" in line:
                    key, value = line.split("=", 1)
                    values.setdefault(key.strip(), value.strip())
    except OSError:
        return None
    return values if in_group or values else None


def desktop_unescape(value, keep_other_escapes=False):
    """Undo the desktop-entry string escapes (\\s \\n \\t \\r and \\\\).

    With keep_other_escapes, any other backslash pair (such as \\" inside an Exec
    argument) is left as written, so the Exec quoting rules can handle it afterwards.
    """
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            if nxt in DESKTOP_ESCAPES:
                out.append(DESKTOP_ESCAPES[nxt])
            elif keep_other_escapes:
                out.append(ch + nxt)
            else:
                out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def localized_name(entry):
    locales = []
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        loc = os.environ.get(var)
        if loc and loc not in ("C", "POSIX"):
            locales.append(loc.split(".")[0].split("@")[0])
            break
    candidates = []
    for loc in locales:
        lang = loc.split("_")[0]
        candidates += [loc, lang]
    for cand in candidates:
        if entry.get(f"Name[{cand}]"):
            return desktop_unescape(entry[f"Name[{cand}]"])
    return desktop_unescape(entry.get("Name", ""))


def is_true(value):
    return (value or "").strip().lower() == "true"


def program_available(program):
    if not program:
        return False
    if "/" in program:
        return os.path.isfile(program) and os.access(program, os.X_OK)
    return shutil.which(program) is not None


def shown_in_desktop(entry):
    current = [d for d in (os.environ.get("XDG_CURRENT_DESKTOP") or "").split(":") if d]
    if not current:
        return True
    only = [d for d in (entry.get("OnlyShowIn") or "").split(";") if d]
    if only and not any(d in current for d in only):
        return False
    not_show = [d for d in (entry.get("NotShowIn") or "").split(";") if d]
    return not any(d in current for d in not_show)


def split_exec(exec_line):
    """Split a desktop entry Exec value into arguments (desktop-entry quoting rules)."""
    args, cur, in_arg, quoted, i = [], [], False, False, 0
    while i < len(exec_line):
        ch = exec_line[i]
        if quoted:
            if ch == "\\" and i + 1 < len(exec_line) and exec_line[i + 1] in '"`$\\':
                cur.append(exec_line[i + 1])
                i += 2
                continue
            if ch == '"':
                quoted = False
                i += 1
                continue
            cur.append(ch)
        elif ch == '"':
            quoted = True
            in_arg = True
        elif ch in " \t":
            if in_arg:
                args.append("".join(cur))
                cur, in_arg = [], False
        else:
            cur.append(ch)
            in_arg = True
        i += 1
    if in_arg:
        args.append("".join(cur))
    return args


def expand_exec(args, entry, path):
    """Drop or expand Exec field codes. No files or URLs are passed at startup."""
    out = []
    for arg in args:
        if len(arg) == 2 and arg[0] == "%":
            if arg[1] in FIELD_CODES:
                continue
            if arg[1] == "i":
                icon = entry.get("Icon")
                if icon:
                    out += ["--icon", icon]
                continue
            if arg[1] == "c":
                out.append(localized_name(entry))
                continue
            if arg[1] == "k":
                out.append(path)
                continue
        res, i = [], 0
        while i < len(arg):
            if arg[i] == "%" and i + 1 < len(arg):
                nxt = arg[i + 1]
                if nxt == "%":
                    res.append("%")
                    i += 2
                    continue
                if nxt in FIELD_CODES or nxt in "ick":
                    i += 2
                    continue
            res.append(arg[i])
            i += 1
        out.append("".join(res))
    return out


def launch_command(entry, path):
    """The shell command that starts this desktop entry, or "" when it has none."""
    execline = desktop_unescape(entry.get("Exec", ""), keep_other_escapes=True)
    args = expand_exec(split_exec(execline), entry, path) if execline else []
    # Flatpak entries wrap forwarded files in @@u ... @@ or @@f ... @@; drop the markers.
    args = [a for a in args if a not in ("@@", "@@u", "@@U", "@@f", "@@F")]
    if not args:
        if is_true(entry.get("DBusActivatable")) and shutil.which("gio"):
            args = ["gio", "launch", path]
        else:
            return ""
    if is_true(entry.get("Terminal")):
        args = terminal_prefix() + args
    return " ".join(shlex.quote(a) for a in args)


def desktop_files(directory):
    found = []
    for root, dirs, files in os.walk(directory):
        dirs.sort()
        for name in sorted(files):
            if name.endswith(".desktop"):
                full = os.path.join(root, name)
                rel = os.path.relpath(full, directory)
                found.append((rel.replace(os.sep, "-"), full))
    return found


def installed_apps():
    """Installed applications for the Startup apps picker, sorted by name.

    Each app is {"desktop": ID, "name": NAME, "command": COMMAND, "icon": ICON}.
    """
    seen, apps = set(), []
    for directory in application_dirs():
        if not os.path.isdir(directory):
            continue
        for desktop_id, path in desktop_files(directory):
            if desktop_id in seen:
                continue
            seen.add(desktop_id)  # an earlier directory hides later entries with the same id
            entry = read_desktop_entry(path)
            if not entry or entry.get("Type", "Application") != "Application":
                continue
            if is_true(entry.get("Hidden")) or is_true(entry.get("NoDisplay")):
                continue
            if not shown_in_desktop(entry):
                continue
            try_exec = desktop_unescape(entry.get("TryExec", ""))
            if try_exec and not program_available(try_exec):
                continue
            command = launch_command(entry, path)
            if not command:
                continue
            if not try_exec:
                first = split_exec(desktop_unescape(entry.get("Exec", ""), keep_other_escapes=True))
                program = first[0] if first else ""
                if program and not program_available(program):
                    if not (is_true(entry.get("DBusActivatable")) and shutil.which("gio")):
                        continue
            name = localized_name(entry) or desktop_id[:-len(".desktop")]
            apps.append({
                "desktop": desktop_id,
                "name": name,
                "command": command,
                "icon": entry.get("Icon", ""),
            })
    apps.sort(key=lambda a: (a["name"].casefold(), a["desktop"]))
    return apps


def find_app(desktop_id):
    wanted = desktop_id if desktop_id.endswith(".desktop") else desktop_id + ".desktop"
    for app in installed_apps():
        if app["desktop"] == wanted:
            return app
    return None


def app_matches(app, query):
    """Picker search: every word of the query is in the name, id or command."""
    words = (query or "").casefold().split()
    haystack = " ".join((app["name"], app["desktop"], app["command"])).casefold()
    return all(word in haystack for word in words)


def split_items(items):
    """Saved items as (startup apps, startup commands). Items saved before #205 are commands."""
    apps = [i for i in items if i.get("kind") == "app"]
    commands = [i for i in items if i.get("kind") != "app"]
    return apps, commands


def read_items():
    """The saved items as a list of dicts (kind is "app" or "command")."""
    res = run_script(["items"])
    try:
        saved = json.loads(res.stdout or "[]")
    except ValueError:
        saved = []
    items = []
    for item in saved if isinstance(saved, list) else []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        kind = "app" if item.get("kind") == "app" else "command"
        items.append({
            "id": str(item.get("id")),
            "enabled": item.get("enabled") is not False,
            "workspace": str(item.get("workspace") or "current"),
            "name": str(item.get("name") or ""),
            "command": str(item.get("command") or ""),
            "kind": kind,
            "desktop_id": str(item.get("desktop") or ""),
            "wait_on_login": (item.get("wait_on_login") is not False) if kind == "app" else False,
        })
    return items


def last_action():
    return run_script(["last"]).stdout.strip() or "none"


class StartupSettings:
    def __init__(self, dg, Gtk, host=None):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow("Startup", 720, 760,
                                     subtitle="What launches when the Hyprland session starts")
        # demiArch #253: each section has a + button at its bottom that opens its add form
        # (including the application search). The forms stay hidden until then, and a
        # separate Add button next to the workspace selector saves the new item.
        self.adding = None
        self.win.add_header_button("Reset to defaults", self.on_reset)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)
        self.win.content.pack_start(scroll, True, True, 0)

        hint = Gtk.Label(
            label="Each item can be turned on or off, and can open on a chosen workspace. "
                  "Startup apps are picked from the installed applications; Startup commands "
                  "are raw commands. The session pieces (bar, notifications, wallpaper) stay "
                  "as they are.",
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

        # ─────────────────────────────────────────────────────────── Startup apps ──
        apps_card = self.card(box)
        apps_card.pack_start(Gtk.Label(label="Startup apps", xalign=0), False, False, 0)
        apps_hint = Gtk.Label(
            label="Pick from the installed applications. The launch command and flags come "
                  "from the application's .desktop entry.",
            xalign=0)
        apps_hint.set_line_wrap(True)
        dg.style(apps_hint, "demiarch-empty")
        apps_card.pack_start(apps_hint, False, False, 0)
        self.apps_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        apps_card.pack_start(self.apps_list, False, False, 0)

        self.app_add_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.app_search = Gtk.SearchEntry()
        self.app_search.set_placeholder_text("Search installed applications")
        self.app_search.connect("search-changed", self.on_app_search)
        self.app_search.connect("activate", self.on_app_search_activate)
        self.app_add_panel.pack_start(self.app_search, False, False, 0)

        self.installed = installed_apps()
        self.picker = Gtk.ListBox()
        self.picker.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.picker.set_activate_on_single_click(False)
        self.picker.set_filter_func(self.picker_filter)
        self.picker.connect("row-activated", self.on_app_activated)
        for app in self.installed:
            self.picker.add(self.picker_row(app))
        picker_scroll = Gtk.ScrolledWindow()
        picker_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        picker_scroll.set_min_content_height(220)
        picker_scroll.add(self.picker)
        self.app_add_panel.pack_start(picker_scroll, False, False, 0)

        self.app_workspace = self.workspace_combo("current")
        self.app_add_confirm = self.add_confirm_button(self.on_add_app)
        app_row = Gtk.Box(spacing=8)
        app_row.pack_start(Gtk.Label(label="Open on", xalign=0), False, False, 0)
        app_row.pack_start(self.app_workspace, False, False, 0)
        app_row.pack_end(self.app_add_confirm, False, False, 0)
        self.app_add_panel.pack_start(app_row, False, False, 0)
        self.app_add_panel.set_no_show_all(True)
        apps_card.pack_start(self.app_add_panel, False, False, 0)
        self.add_app_button = self.plus_button("Add a startup app")
        self.add_app_button.connect("clicked", self.on_add_app_button)
        apps_card.pack_start(self.add_app_button, False, False, 0)

        # ─────────────────────────────────────────────────────── Startup commands ──
        commands_card = self.card(box)
        commands_card.demiarch_row_id = "startup-commands"  # Settings window Advanced (#661)
        commands_card.pack_start(Gtk.Label(label="Startup commands", xalign=0), False, False, 0)
        commands_hint = Gtk.Label(label="Custom commands, typed as they should run.", xalign=0)
        dg.style(commands_hint, "demiarch-empty")
        commands_card.pack_start(commands_hint, False, False, 0)
        self.commands_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        commands_card.pack_start(self.commands_list, False, False, 0)

        self.add_name = Gtk.Entry()
        self.add_name.set_placeholder_text("Name")
        self.add_command = Gtk.Entry()
        self.add_command.set_placeholder_text("Command")
        self.add_command.connect("activate", self.on_add)
        self.add_workspace = self.workspace_combo("current")
        self.command_add_confirm = self.add_confirm_button(self.on_add)
        self.command_add_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        command_fields = Gtk.Box(spacing=8)
        command_fields.pack_start(self.add_name, True, True, 0)
        command_fields.pack_start(self.add_command, True, True, 0)
        self.command_add_panel.pack_start(command_fields, False, False, 0)
        command_row = Gtk.Box(spacing=8)
        command_row.pack_start(Gtk.Label(label="Open on", xalign=0), False, False, 0)
        command_row.pack_start(self.add_workspace, False, False, 0)
        command_row.pack_end(self.command_add_confirm, False, False, 0)
        self.command_add_panel.pack_start(command_row, False, False, 0)
        self.command_add_panel.set_no_show_all(True)
        commands_card.pack_start(self.command_add_panel, False, False, 0)
        self.add_command_button = self.plus_button("Add a startup command")
        self.add_command_button.connect("clicked", self.on_add_command_button)
        commands_card.pack_start(self.add_command_button, False, False, 0)

        self.reload()

    def card(self, parent):
        card = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card")
        parent.pack_start(card, False, False, 0)
        return card

    def plus_button(self, tooltip):
        """A + card that opens a section's add form (demiArch #253).

        demiArch #353: the card spans the full width of its section, the same width as
        the startup item cards, with the + centered inside it.
        """
        button = self.Gtk.Button(label="+")
        button.set_tooltip_text(tooltip)
        button.get_accessible().set_name(tooltip)
        button.set_hexpand(True)
        button.set_halign(self.Gtk.Align.FILL)
        label = button.get_child()
        if isinstance(label, self.Gtk.Label):
            label.set_halign(self.Gtk.Align.CENTER)
            label.set_xalign(0.5)
        return button

    def add_confirm_button(self, callback):
        """The Add button across from the workspace selector that saves the new item."""
        button = self.Gtk.Button(label="Add")
        self.dg.style(button, "suggested-action")
        button.connect("clicked", callback)
        return button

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

    def clear(self, container):
        for child in list(container.get_children()):
            container.remove(child)

    def reload(self):
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.apps_list)):
            self.loading = True
            self.start_ws_combo.set_active_id(str(read_start_workspace()))
            self.ws_count_combo.set_active_id(str(read_workspace_count()))
            self.clear(self.apps_list)
            self.clear(self.commands_list)
            apps, commands = split_items(read_items())
            if not apps:
                empty = self.Gtk.Label(label="No startup apps yet. Use the + button below.", xalign=0)
                self.dg.style(empty, "demiarch-empty")
                self.apps_list.pack_start(empty, False, False, 0)
            for item in apps:
                self.apps_list.pack_start(self.item_card(item), False, False, 0)
            if not commands:
                empty = self.Gtk.Label(label="No startup commands yet. Use the + button below.", xalign=0)
                self.dg.style(empty, "demiarch-empty")
                self.commands_list.pack_start(empty, False, False, 0)
            for item in commands:
                self.commands_list.pack_start(self.item_card(item), False, False, 0)
            last = last_action()
            if last and last != "none":
                self.win.set_status(f"Last action: {last}")
            self.apps_list.show_all()
            self.commands_list.show_all()
            self.loading = False

    def item_card(self, item):
        Gtk = self.Gtk
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card")

        head = Gtk.Box(spacing=8)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.pack_start(Gtk.Label(label=item["name"], xalign=0), False, False, 0)
        detail = item["command"]
        if item.get("kind") == "app" and item.get("desktop_id"):
            detail = f"{item['desktop_id']}  ·  {item['command']}"
        cmd = Gtk.Label(label=detail, xalign=0)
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
        if item.get("kind") != "app":
            edit = Gtk.Button(label="Edit")
            row.pack_end(edit, False, False, 0)
        # App cards put "Wait on login" above "Open on" / "Remove", so the wait toggle
        # is not right next to the enable toggle at the top of the next card.
        if item.get("kind") == "app":
            wait_row = Gtk.Box(spacing=8)
            wait_label = Gtk.Label(label="Wait on login", xalign=0)
            wait_label.set_tooltip_text(
                "Keep the login loading screen up until this app opens a window"
            )
            if not item["enabled"]:
                self.dg.style(wait_label, "demiarch-empty")
            wait_switch = Gtk.Switch()
            wait_switch.set_valign(Gtk.Align.CENTER)
            wait_switch.set_active(item.get("wait_on_login", True))
            wait_switch.set_sensitive(item["enabled"])
            wait_switch.set_tooltip_text(
                "Keep the login loading screen up until this app opens a window"
            )
            wait_switch.connect("state-set", self.on_wait_on_login, item["id"])
            wait_row.pack_start(wait_label, True, True, 0)
            wait_row.pack_end(wait_switch, False, False, 0)
            card.pack_start(wait_row, False, False, 0)
        card.pack_start(row, False, False, 0)

        if item.get("kind") != "app":
            editor = Gtk.Box(spacing=8)
            name_entry = Gtk.Entry()
            name_entry.set_text(item["name"])
            name_entry.set_placeholder_text("Name")
            command_entry = Gtk.Entry()
            command_entry.set_text(item["command"])
            command_entry.set_placeholder_text("Command")
            save = Gtk.Button(label="Save")
            cancel = Gtk.Button(label="Cancel")
            editor.pack_start(name_entry, True, True, 0)
            editor.pack_start(command_entry, True, True, 0)
            editor.pack_start(save, False, False, 0)
            editor.pack_start(cancel, False, False, 0)
            editor.set_no_show_all(True)
            card.pack_start(editor, False, False, 0)
            edit.connect("clicked", self.on_edit_toggle, editor)
            cancel.connect("clicked", self.on_edit_toggle, editor)
            save.connect("clicked", self.on_edit_save, item["id"], name_entry, command_entry)
            command_entry.connect("activate", self.on_edit_save, item["id"], name_entry,
                                  command_entry)
            name_entry.connect("activate", self.on_edit_save, item["id"], name_entry,
                               command_entry)
        return card

    def on_edit_toggle(self, _b, editor):
        if editor.get_visible():
            editor.hide()
        else:
            editor.set_no_show_all(False)
            editor.show_all()

    def on_edit_save(self, _w, item_id, name_entry, command_entry):
        name = name_entry.get_text().strip()
        command = command_entry.get_text().strip()
        if not name or not command:
            self.win.set_status("A name and a command are needed", error=True)
            return
        self.apply(["edit", item_id, name, command], f"Updated {name}")

    def picker_row(self, app):
        Gtk = self.Gtk
        row = Gtk.ListBoxRow()
        row.app = app
        line = Gtk.Box(spacing=8)
        line.set_margin_top(4)
        line.set_margin_bottom(4)
        line.set_margin_start(6)
        line.set_margin_end(6)
        if app.get("icon"):
            line.pack_start(Gtk.Image.new_from_icon_name(app["icon"], Gtk.IconSize.MENU),
                            False, False, 0)
        line.pack_start(Gtk.Label(label=app["name"], xalign=0), False, False, 0)
        detail = Gtk.Label(label=app["command"], xalign=1)
        detail.set_ellipsize(3)
        self.dg.style(detail, "demiarch-empty")
        line.pack_end(detail, True, True, 0)
        row.add(line)
        return row

    def picker_filter(self, row):
        return app_matches(row.app, self.app_search.get_text())

    def on_app_search(self, _entry):
        self.picker.invalidate_filter()
        selected = self.picker.get_selected_row()
        if selected is not None and not self.picker_filter(selected):
            self.picker.unselect_all()

    def selected_app(self):
        row = self.picker.get_selected_row()
        return row.app if row is not None else None

    def add_app(self, app):
        workspace = self.app_workspace.get_active_id() or "current"
        if self.apply(["add-app", app["desktop"], workspace], f"Added {app['name']}"):
            self.picker.unselect_all()
            self.app_workspace.set_active_id("current")
            self.app_search.set_text("")
            self.set_adding(None)

    def set_adding(self, mode):
        """Show the add form for mode ("app" or "command"), or hide both when mode is None."""
        self.adding = mode
        for panel, shown in ((self.app_add_panel, mode == "app"),
                             (self.command_add_panel, mode == "command")):
            panel.set_no_show_all(not shown)
            if shown:
                panel.show_all()
            else:
                panel.hide()
        if mode == "app":
            self.app_search.grab_focus()
        elif mode == "command":
            self.add_name.grab_focus()

    def on_add_app_button(self, _b=None):
        """+ under Startup apps: open the app picker, or close it again. Saving is the Add button."""
        self.set_adding(None if self.adding == "app" else "app")

    def on_add_command_button(self, _b=None):
        """+ under Startup commands: open the command form, or close it again."""
        self.set_adding(None if self.adding == "command" else "command")

    def on_add_app(self, _b=None):
        app = self.selected_app()
        if app is None:
            self.win.set_status("Pick an application from the list first", error=True)
            return
        self.add_app(app)

    def on_app_search_activate(self, _entry):
        """Enter in the search box selects the first match; the Add button saves it."""
        if self.selected_app() is None:
            for row in self.picker.get_children():
                if row.get_visible() and self.picker_filter(row):
                    self.picker.select_row(row)
                    break
        row = self.picker.get_selected_row()
        if row is not None:
            row.grab_focus()

    def on_app_activated(self, _list, row):
        # Double-click or Enter on a row only selects it; the Add button saves it, so the
        # workspace can be chosen first (demiArch #253).
        self.picker.select_row(row)

    def apply(self, args, ok_text):
        res = run_script(args)
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(msg.replace("startup.sh: ", ""), error=True)
        else:
            self.win.set_status(ok_text)
        self.reload()
        # reload() shows the last action; keep this change's result or error visible.
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(msg.replace("startup.sh: ", ""), error=True)
        else:
            self.win.set_status(ok_text)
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

    def on_wait_on_login(self, _s, state, item_id):
        if not self.loading:
            self.apply(["wait-on-login", item_id, "on" if state else "off"],
                       "Login waits for this app" if state else "Login skips waiting for this app")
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
            self.set_adding(None)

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
    if "--apps" in argv[1:]:
        for app in installed_apps():
            print("\t".join((app["desktop"], app["name"], app["command"])))
        return 0
    if "--app" in argv[1:]:
        index = argv.index("--app")
        desktop_id = argv[index + 1] if index + 1 < len(argv) else ""
        app = find_app(desktop_id) if desktop_id else None
        if app is None:
            print(f"startup-settings.py: no installed application called {desktop_id}",
                  file=sys.stderr)
            return 1
        print("\t".join((app["desktop"], app["name"], app["command"])))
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
