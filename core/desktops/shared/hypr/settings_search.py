"""Global search index for the combined Settings window (#661, part 6 of 7).

The index is built in memory from installed, static files only: the settings app registry,
the Hyprland schema and PANEL_SETTINGS below. It never opens a panel and never reads live
network or device data, or the user's saved values.
"""
import json
import os
import re

# page: ((setting id, visible label, description, related Hyprland key), ...)
# A panel row is identified as "<page>/<setting>". The first part of an existing part 5 row id
# is reused as it is.
PANEL_SETTINGS = {
    "wallpaper": (
        ("color-scheme", "Color Scheme", "Choose the color scheme for the desktop theme.", ""),
        ("library", "Library", "Wallpaper library and folders.", ""),
    ),
    "bar": (
        ("bar_height", "Bar height", "Height of the top and bottom bars.", ""),
        ("show_top", "Show top bar", "Show the settings button, window title, clock and power button.", ""),
        ("show_bottom", "Show bottom bar", "Show workspaces, taskbar windows and system status.", ""),
        ("auto_hide", "Auto-hide", "Hide the bars until the pointer reaches the screen edge.", ""),
        ("follow_dragged_window", "Follow dragged window", "Choose whether dragging a taskbar window card switches workspace.", ""),
        ("hover_previews", "Hover previews", "Show window previews when hovering over taskbar windows.", ""),
        ("chrome_dnd", "Drag and drop", "Drag taskbar windows to reorder them or move them.", ""),
        ("spatial_taskbar_order", "Order windows by screen position", "Arrange taskbar windows from left to right and top to bottom.", ""),
        ("edge_flush", "Flush edges", "Square the corners that touch the screen edge.", ""),
        ("border_size", "Border size", "Width of the bar borders.", ""),
        ("rounding", "Corner rounding", "How rounded the bar corners are.", ""),
        ("animate_border_angle", "Animate borders", "Move the border gradient.", ""),
        ("rounding_power", "Corner shape", "Higher values make rounded corners squarer.", ""),
        ("outer_border_ring", "Outer border ring", "Draw a dark ring around the bar borders.", ""),
        ("popup_dim_opacity", "Popup dim strength", "Opacity of the dim behind popups, from 0 to 1.", ""),
        ("popup_dim", "Dim behind popups", "Dim the monitor showing a bar or tray popup.", ""),
    ),
    "datetime": (
        ("hour", "Time format", "12-hour or 24-hour time.", ""),
        ("seconds", "Show seconds", "Show seconds on the bar clock.", ""),
        ("date-style", "Date style", "How the date card is written.", ""),
        ("custom_date", "Custom date format", "Custom strftime format for the date.", ""),
        ("custom_time", "Custom time format", "Custom strftime format for the time.", ""),
    ),
    "notifications": (
        ("popup-position", "Popup position", "The screen corner or edge where notification popups appear.", ""),
        ("control-center", "Control center", "The corner of the notification center.", ""),
    ),
    "displays": (
        ("arrangement", "Arrangement", "Arrange monitors by dragging them.", ""),
        ("snap-edges", "Snap edges", "Snap monitor edges together when arranging.", ""),
        ("enabled", "Enabled", "Turn the selected monitor on or off.", ""),
        ("resolution", "Resolution", "Resolution of the selected monitor.", ""),
        ("refresh-rate", "Refresh rate", "Refresh rate of the selected monitor.", ""),
        ("scale", "Scale", "Scale of the selected monitor.", ""),
        ("rotation", "Rotation", "Rotation of the selected monitor.", ""),
        ("mirror", "Mode", "Extend or mirror the selected monitor.", ""),
        ("vrr", "Adaptive sync (VRR)", "Variable refresh rate of the selected monitor.", ""),
        ("hdr", "Color / HDR", "Color management and HDR of the selected monitor.", ""),
        ("auto-hdr", "Automatic HDR", "Switch to HDR when a fullscreen app uses HDR.", "render:cm_auto_hdr"),
        ("displays-bitdepth", "Bit depth", "Color bit depth of the selected monitor.", ""),
        ("displays-position", "Position", "Manual X and Y position of the selected monitor.", ""),
    ),
    "windows": (
        ("desktop-mode", "Current desktop mode", "Floating or tiling desktop mode.", ""),
        ("title-bars", "Title bars", "Which desktop modes display window title bars.", ""),
        ("focus-hover", "Focus on hover", "Which desktop modes focus windows when the pointer hovers.", ""),
        ("reduced-effects", "Reduced Effects / Low-Power", "Turn off blur, shadows and wobbly windows for low-power graphics.", ""),
        ("border-size", "Border size", "Width of window borders, in pixels.", "general:border_size"),
        ("rounding", "Corner rounding", "How rounded window corners are.", "decoration:rounding"),
        ("gaps-in", "Gaps between windows", "Space between neighboring windows.", "general:gaps_in"),
        ("gaps-out", "Gaps around the edges", "Space between windows and the screen edges.", "general:gaps_out"),
        ("animations", "Animations", "Animate windows, workspaces and layers.", "animations:enabled"),
        ("wobble", "Wobbly windows", "Floating windows wobble while moved or resized.", "decoration:wobble:enabled"),
        ("tiling-layout", "Tiling layout", "Choose how tiled windows are arranged.", ""),
        ("single-window-aspect-ratio", "Single window aspect ratio", "Width, height ratio a lone tiled window is fitted to.", "layout:single_window_aspect_ratio"),
    ),
    "keyboard": (
        ("numlock", "Start with Num Lock on", "Turn on Num Lock when your desktop starts.", "input:numlock_by_default"),
        ("caps-lock", "Swap Caps Lock and Super", "The Caps Lock key acts as Super.", ""),
        ("pointer-speed", "Pointer speed", "Mouse sensitivity.", "input:sensitivity"),
        ("accel-profile", "Acceleration profile", "Mouse acceleration profile.", "input:accel_profile"),
        ("touchpad-speed", "Touchpad scroll speed", "Multiplier for touchpad scrolling.", "input:touchpad:scroll_factor"),
        ("natural-scroll", "Natural scrolling", "Touchpad content moves with your fingers.", "input:touchpad:natural_scroll"),
        ("tap-to-click", "Tap to click", "Tapping the touchpad clicks.", "input:touchpad:tap-to-click"),
    ),
    "shortcuts": (
        ("cheatsheet", "Open Keys / Cheatsheet", "Every keyboard shortcut of the desktop.", ""),
    ),
    "cursor": (
        ("enabled", "Use demiarch-cursor", "Draw the demiarch-cursor pointer.", "plugin:demiarch_cursor:enabled"),
        ("size", "Size", "Size of the demiarch-cursor pointer.", "plugin:demiarch_cursor:size"),
        ("morph-style", "Morph style", "How the cursor morphs between shapes.", "plugin:demiarch_cursor:morph_style"),
        ("morph-duration", "Morph duration", "How long the cursor takes to morph.", "plugin:demiarch_cursor:morph_ms"),
        ("theme", "Cursor theme", "The cursor theme.", "demiarch:cursor:theme"),
        ("theme-size", "Theme size", "Size of the cursor theme.", "demiarch:cursor:theme_size"),
        ("import-theme", "Import cursor theme", "Import a cursor theme archive or folder.", ""),
        ("packs", "demiarch-cursor packs", "Custom cursor packs.", "plugin:demiarch_cursor:pack"),
        ("trails-enabled", "Use cursor trails", "Draw an optional ribbon, particles or tether behind the pointer.", ""),
        ("trails-preset", "Cursor trail preset", "Choose a built-in or your own cursor trail.", ""),
        ("trails-size", "Cursor trail size", "Width of the ribbon or size of particles and tether points.", ""),
        ("trails-amount", "Cursor trail density or length", "Number of particles or length of the cursor trail.", ""),
        ("trails-fade", "Cursor trail fade time", "How long the cursor trail lasts after the pointer stops.", ""),
    ),
    "sound": (
        ("mute", "Mute", "Mute the sound output.", ""),
        ("output", "Output", "Speakers and headphones.", ""),
        ("input", "Input", "Microphone and other input devices.", ""),
        ("applications", "Applications", "Volume of individual applications.", ""),
    ),
    "network": (
        ("wifi", "Wi-Fi", "Turn Wi-Fi on or off.", ""),
        ("active-connections", "Active Connections", "Connections that are active now.", ""),
        ("wifi-networks", "Wi-Fi Networks", "Available wireless networks.", ""),
        ("vpn", "VPN Connections", "Virtual private networks.", ""),
        ("saved-profiles", "Saved Profiles", "Saved network connections.", ""),
        ("network-profile-edit", "Edit a saved network profile", "Edit a saved network profile manually.", ""),
    ),
    "bluetooth": (
        ("power", "Power", "Turn Bluetooth on or off.", ""),
        ("connected", "Connected", "Connected Bluetooth devices.", ""),
        ("paired", "Paired", "Paired Bluetooth devices.", ""),
        ("nearby", "Nearby", "Nearby Bluetooth devices.", ""),
    ),
    "apps": (
        ("installed", "demiArch apps", "Install optional apps and choose which ones are managed.", ""),
        ("assistant", "Local AI assistant", "Turn the optional local assistant on or off.", ""),
        ("apps-newtab", "Themed new-tab page", "Use the wallpaper-colored page for Brave Origin's homepage and new tabs.", ""),
        ("apps-sync", "Sync an app's config with the bundled one", "Replace an app's config with the bundled one after a backup.", ""),
        ("apps-assistant-uninstall", "Uninstall the local AI assistant", "Remove the local assistant and what it installed.", ""),
    ),
    "startup": (
        ("start-session", "Start session on", "The workspace the session starts on.", ""),
        ("workspace-count", "Workspaces shown by default", "How many workspaces are shown.", ""),
        ("startup-apps", "Startup apps", "Applications that start with the session.", ""),
        ("startup-commands", "Startup commands", "Custom commands that run at startup.", ""),
    ),
    "screensaver": (
        ("enabled", "Screensaver", "Turn the screensaver on when the computer is idle.", ""),
        ("start-after", "Start after", "Idle time before the screensaver starts.", ""),
        ("mode", "Mode", "Screensaver mode or wallpaper slideshow.", ""),
        ("effects", "Effects", "Screensaver effects.", ""),
        ("picture", "Picture", "ASCII art for the screensaver.", ""),
        ("screen-off", "Turn the screen off", "Turn the screen off after the screensaver.", ""),
        ("turn-off-after", "Turn off after", "Time before the screen turns off.", ""),
        ("lock", "Lock when the screensaver starts", "Lock the session when the screensaver starts.", ""),
        ("mouse", "End on mouse movement", "End the screensaver when the mouse moves.", ""),
    ),
    "login": (
        ("preset", "Background preset", "Background preset of the login screen.", ""),
        ("animation", "Animation", "Login screen animation.", ""),
        ("animation_frame_delay", "Frame delay (ms)", "Time between animation frames.", ""),
        ("animation_timeout_sec", "Stop animation after (seconds, 0 = never)", "When the login animation stops.", ""),
        ("bg", "Background", "Login screen background color.", ""),
        ("fg", "Text", "Login screen text color.", ""),
        ("border_fg", "Border", "Login screen border color.", ""),
        ("error_bg", "Error background", "Login screen error background color.", ""),
        ("error_fg", "Error text", "Login screen error text color.", ""),
        ("colormix_col1", "Gradient color 1", "First gradient color.", ""),
        ("colormix_col2", "Gradient color 2", "Second gradient color.", ""),
        ("colormix_col3", "Gradient color 3", "Third gradient color.", ""),
        ("default-input", "Focus first", "The field focused first on the login screen.", ""),
        ("bigclock", "Big clock", "Show a big clock on the login screen.", ""),
        ("clock", "Clock format (strftime, null hides it)", "Custom clock format of the login screen.", ""),
        ("bigclock-12hr", "Big clock in 12-hour format", "Show the big clock in 12-hour format.", ""),
        ("bigclock-seconds", "Big clock shows seconds", "Show seconds on the big clock.", ""),
        ("hide-borders", "Hide the box borders", "Hide borders of the login box.", ""),
        ("hide-key-hints", "Hide the key hints", "Hide the key hints on the login screen.", ""),
        ("blank-box", "Solid box background", "Use a solid background for the login box.", ""),
        ("numlock", "Start with Num Lock on", "Turn on Num Lock at the login screen.", ""),
    ),
    "updates": (
        ("version", "Installed version", "The installed version of demiArch.", ""),
        ("updates", "Updates", "Status of available updates.", ""),
        ("last-checked", "Last checked", "When updates were last checked.", ""),
        ("packages", "System packages", "System package updates.", ""),
        ("updates-channel", "Release channel", "The release channel for updates.", ""),
        ("automatic", "Automatic updates", "Schedule of automatic updates.", ""),
    ),
}

# Interchangeable words. A search word also matches the other words of its group.
SYNONYM_GROUPS = (
    ("wi fi", "wifi", "wireless"),
    ("monitor", "display", "screen"),
    ("audio", "volume", "sound"),
    ("clock", "time"),
    ("keyboard layout", "xkb", "kb layout"),
)

# Phrases that point to one setting, by Hyprland key or panel id.
TARGET_SYNONYMS = {
    "cursor:invisible": ("hide cursor", "invisible cursor"),
    "input:kb_layout": ("keyboard layout", "xkb"),
    "input:kb_variant": ("keyboard layout", "xkb"),
}

# Synonyms for every setting of a page.
PAGE_SYNONYMS = {
    "network": ("wifi", "wireless"),
    "displays": ("monitor", "display", "screen"),
    "sound": ("audio", "volume", "sound"),
    "datetime": ("clock", "time"),
}

_SEPARATORS = re.compile(r"[:_\-.]")


def normalize(text):
    text = _SEPARATORS.sub(" ", str(text or "").casefold())
    return " ".join(text.split())


def _breadcrumb(sw, page, subsection="", advanced=False):
    parts = []
    for category, (pid, title, _ids, _schema) in sw.pages():
        if pid == page:
            parts = [category, title]
            break
    if advanced:
        parts.append("Advanced")
    if subsection:
        parts.append(subsection)
    return " › ".join(parts)


def read_registry(sw):
    """Static Name, Comment and Keywords of each registered settings app."""
    folder = os.path.join(os.path.dirname(sw.HERE), "settings-apps")
    out = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if not (name.startswith("demiarch-") and name.endswith(".desktop")):
            continue
        data = {}
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line.startswith("[") and line != "[Desktop Entry]":
                        break
                    if "=" in line and not line.startswith("#"):
                        key, value = line.split("=", 1)
                        if key in ("Name", "Comment", "Keywords"):
                            data[key] = value
        except OSError:
            continue
        out[name[len("demiarch-"):-len(".desktop")]] = data
    return out


def _expand_synonyms(text):
    """Synonym words for the groups whose words occur in text."""
    padded = " " + normalize(text) + " "
    extra = []
    for group in SYNONYM_GROUPS:
        if any(" " + normalize(word) + " " in padded for word in group):
            extra.extend(group)
    return extra


def build_index(sw):
    """Every searchable entry, in sidebar and schema order."""
    with open(os.path.join(sw.HERE, "hyprland-settings-schema.json"), encoding="utf-8") as fh:
        options = json.load(fh)["options"]
    by_key = {opt["key"]: opt for opt in options}
    registry = read_registry(sw)
    entries = []

    def add(ident, page, kind, widget, label, keywords="", description="", subsection="",
            advanced=False, key="", fallback=""):
        synonyms = list(PAGE_SYNONYMS.get(page, ()))
        synonyms.extend(_expand_synonyms(" ".join((key or "", label, keywords))))
        for target in (key, ident):
            synonyms.extend(TARGET_SYNONYMS.get(target, ()))
        entry = {
            "id": ident, "page": page, "kind": kind, "widget": widget, "label": label,
            "key": key, "description": description, "keywords": keywords,
            "subsection": subsection, "advanced": advanced, "fallback": fallback,
            "synonyms": " ".join(dict.fromkeys(synonyms)),
            "breadcrumb": _breadcrumb(sw, page, subsection, advanced),
        }
        entry["_key"] = normalize(key)
        entry["_id"] = normalize(ident)
        entry["_label"] = normalize(label)
        entry["_primary"] = normalize(" ".join((key, ident, label)))
        entry["_other"] = normalize(" ".join((description, keywords, subsection, entry["synonyms"],
                                              entry["breadcrumb"])))
        entry["_all"] = entry["_primary"] + " " + entry["_other"]
        entries.append(entry)

    for _category, (page, title, ids, _cats) in sw.pages():
        comments, keywords = [], []
        names = []
        for ident in ids:
            data = registry.get(ident, {})
            if data.get("Name"):
                names.append(data["Name"])
            if data.get("Comment"):
                comments.append(data["Comment"])
            keywords.extend(k for k in data.get("Keywords", "").split(";") if k)
        add("page/" + page, page, "page", "", title,
            keywords=" ".join(names + keywords), description=" ".join(comments))

        advanced_entries = set(sw.ADVANCED.get(page, ()))
        for setting, label, description, related in PANEL_SETTINGS.get(page, ()):
            related_opt = by_key.get(related)
            kw = ""
            if related_opt is not None:
                kw = " ".join((related, related_opt["label"], related_opt["category"],
                               related_opt["description"]))
            elif related:
                kw = related
            add(page + "/" + setting, page, "panel", setting, label, keywords=kw,
                description=description, advanced=setting in advanced_entries,
                key=related,
                fallback=page + "/tiling-layout"
                if page == "windows" and related.split(":")[0] in ("layout", "dwindle", "master", "scrolling")
                else "")
        if "reset" in advanced_entries:
            add(page + "/reset", page, "panel", "reset", "Reset to defaults",
                description="Restore the settings of this page to their defaults.", advanced=True)

        visible, hidden = sw.page_hyprland_keys(page, options)
        hidden_set = set(hidden)
        selected = set(visible) | hidden_set
        for opt in options:
            key = opt["key"]
            if key not in selected:
                continue
            sub = opt.get("subsection") or ""
            cat = opt["category"]
            section = cat.title() + (" › " + sub.replace(":", " › ") if sub else "")
            add(key, page, "hyprland", key, opt["label"], keywords=cat,
                description=opt["description"], subsection=section,
                advanced=key in hidden_set, key=key)
    return entries


def search(index, query, limit=None):
    """Entries matching every word of query, best first."""
    q = normalize(query)
    if not q:
        return []
    raw = str(query).strip().casefold()
    words = q.split()
    results = []
    for order, entry in enumerate(index):
        if not all(word in entry["_all"] for word in words):
            continue
        label, key = entry["_label"], entry["_key"]
        if (raw and raw in (entry["key"].casefold(), entry["label"].casefold(), entry["id"].casefold())) \
                or q == label or (key and q == key) or q == entry["_id"]:
            rank = 0
        elif label.startswith(q) or (key and key.startswith(q)):
            rank = 1
        elif all(word in entry["_primary"] for word in words):
            rank = 2
        else:
            rank = 3
        results.append((rank, 0 if entry["kind"] == "page" and rank <= 1 else 1, order, entry))
    # A phrase written to point at one setting puts that setting first among its peers.
    def tie(item):
        rank, page_first, order, entry = item
        direct = any(normalize(s) == q for t in (entry["key"], entry["id"])
                     for s in TARGET_SYNONYMS.get(t, ()))
        page_synonym = entry["kind"] == "page" and any(
            normalize(s) == q for s in PAGE_SYNONYMS.get(entry["page"], ()))
        # A synonym for a whole page makes that page behave like a label prefix.
        if direct and rank > 0:
            rank = 0
        elif page_synonym and rank > 1:
            rank = 1
        return (rank, 0 if page_synonym else 1, page_first, order)
    results.sort(key=tie)
    out = [item[3] for item in results]
    return out if limit is None else out[:limit]


def resolve(index, key):
    """The entry --setting KEY names: a Hyprland key, a page/setting id or a page."""
    if not key:
        return None
    for entry in index:
        if entry["id"] == key:
            return entry
    for entry in index:
        if entry["key"] == key:
            return entry
    for entry in index:
        if entry["kind"] == "page" and entry["page"] == key:
            return entry
    return None


SEARCH_TIMEOUT_MS = 5000
# Pages that build or rebuild some controls after they are first shown.
ASYNC_PAGES = ("displays", "sound", "network", "bluetooth", "updates")
# Pages with controls that exist only in some states, such as when a network is available.
OPTIONAL_PAGES = ("network", "apps", "bluetooth")
HIGHLIGHT_MS = 2000
RESULT_LIMIT = 60


def _add_layout_manifest():
    """Add the tiling layout card's options, read from the card's static option table."""
    import ast
    here = os.path.dirname(os.path.realpath(__file__))
    rows = list(PANEL_SETTINGS["windows"])
    known = {row[3] for row in rows if row[3]}
    try:
        with open(os.path.join(here, "tiling-layout.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
    except (OSError, SyntaxError):
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "opt":
            args = [a.value if isinstance(a, ast.Constant) else None for a in node.args]
            if len(args) >= 5 and isinstance(args[0], str) and args[0] not in known:
                rows.append((args[0], str(args[3] or args[0]), str(args[4] or ""), args[0]))
                known.add(args[0])
    PANEL_SETTINGS["windows"] = tuple(rows)


class SearchUI:
    def __init__(self, shell, sw, split, side):
        self.shell, self.sw = shell, sw
        self.dg, self.Gtk, self.GLib = shell.dg, shell.Gtk, shell.GLib
        Gtk, dg = self.Gtk, self.dg
        self.jump_source = None
        self.highlight_source = None
        self.highlighted = None
        self.note = None
        self.last_target = None
        self.results = []
        self.css = dg.add_extra_css(
            ".demiarch-search-highlight { outline: 2px solid #e8c872; outline-offset: 2px;"
            " border-radius: 4px; background-color: alpha(#e8c872, 0.18); }"
        )

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        column.set_size_request(220, -1)
        self.column = column
        split.remove(side)
        self.entry = Gtk.SearchEntry()
        self.entry.set_placeholder_text("Search settings")
        self.entry.set_width_chars(12)
        column.pack_start(self.entry, False, False, 0)
        self.stack = Gtk.Stack()
        column.pack_start(self.stack, True, True, 0)
        self.stack.add_named(side, "pages")
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.set_activate_on_single_click(True)
        scroll.add(self.list)
        self.stack.add_named(scroll, "results")
        split.pack_start(column, False, False, 0)
        split.reorder_child(column, 0)

        self.entry.connect("changed", self.on_changed)
        self.entry.connect("activate", self.on_activate)
        self.entry.connect("stop-search", lambda *_: self.clear())
        self.entry.connect("key-press-event", self.on_entry_key)
        self.list.connect("row-activated", lambda _l, row: self.open(row.entry))
        # The window's own handler was connected first and closes it on Escape.
        shell.win.dismiss_search = self.dismiss_search
        self.focused_once = False
        shell.win.connect("map", self.on_map)

    def on_map(self, *_args):
        if not self.focused_once:
            self.focused_once = True
            self.GLib.idle_add(self.focus_initial)
        return False

    def focus_initial(self):
        if not self.shell.cleaned and not getattr(self.shell, "search_jumped", False):
            self.entry.grab_focus()
        return False

    def clear(self):
        self.entry.set_text("")
        self.on_changed(self.entry)

    def on_changed(self, entry):
        Gtk, dg = self.Gtk, self.dg
        for child in self.list.get_children():
            self.list.remove(child)
        query = entry.get_text()
        if not normalize(query):
            self.results = []
            self.stack.set_visible_child_name("pages")
            self.column.set_size_request(220, -1)
            return
        self.results = search(self.shell.search_index, query)
        for result in self.results[:RESULT_LIMIT]:
            row = Gtk.ListBoxRow()
            row.entry = result
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_border_width(6)
            title = Gtk.Label(label=result["label"], xalign=0)
            title.set_line_wrap(True)
            title.set_max_width_chars(32)
            dg.style(title, "name")
            crumb = Gtk.Label(label=result["breadcrumb"], xalign=0)
            crumb.set_line_wrap(True)
            crumb.set_max_width_chars(36)
            dg.style(crumb, "demiarch-empty")
            box.pack_start(title, False, False, 0)
            box.pack_start(crumb, False, False, 0)
            row.add(box)
            self.list.add(row)
        if not self.results:
            row = Gtk.ListBoxRow()
            row.entry = None
            row.set_selectable(False)
            row.set_activatable(False)
            row.add(Gtk.Label(label="No matching settings", xalign=0))
            self.list.add(row)
        self.list.show_all()
        first = self.list.get_row_at_index(0)
        if first is not None and getattr(first, "entry", None) is not None:
            self.list.select_row(first)
        self.stack.set_visible_child_name("results")
        self.column.set_size_request(320, -1)

    def on_activate(self, entry):
        results = search(self.shell.search_index, entry.get_text(), limit=RESULT_LIMIT)
        if not results:
            return
        selected = self.list.get_selected_row()
        chosen = getattr(selected, "entry", None) if selected is not None else None
        if chosen is None or chosen not in results:
            chosen = results[0]
        self.open(chosen)

    def on_entry_key(self, _entry, event):
        name = key_name(event)
        if name in ("Down", "Up") and self.results:
            count = min(len(self.results), RESULT_LIMIT)
            row = self.list.get_selected_row()
            index = row.get_index() if row is not None else -1
            index = min(count - 1, index + 1) if name == "Down" else max(0, index - 1)
            target = self.list.get_row_at_index(index)
            if target is not None:
                self.list.select_row(target)
            return True
        if name == "Escape" and self.entry.get_text():
            self.clear()
            self.entry.grab_focus()
            return True
        return False

    def dismiss_search(self):
        if self.entry.get_text():
            self.clear()
            self.entry.grab_focus()
            return True
        return False

    def open(self, entry):
        if entry is None:
            return False
        self.clear()
        return self.jump(entry)

    def _cancel_jump(self):
        if self.jump_source is not None:
            self.GLib.source_remove(self.jump_source)
            self.jump_source = None

    def cleanup(self):
        self._cancel_jump()
        if self.highlight_source is not None:
            self.GLib.source_remove(self.highlight_source)
            self.highlight_source = None

    def clear_note(self):
        if self.note is not None:
            parent = self.note.get_parent()
            if parent is not None:
                parent.remove(self.note)
            self.note.destroy()
            self.note = None

    def show_note(self, page, text):
        """Show a short inline note at the top of a page."""
        root = self.shell.pages[page][0]
        Gtk = self.Gtk
        if not isinstance(root, Gtk.Box):
            self.shell.win.set_status(text)
            return
        note = Gtk.Label(label=text, xalign=0)
        note.set_line_wrap(True)
        self.dg.style(note, "demiarch-empty")
        if not hasattr(root, "content") or not isinstance(root.content, Gtk.Box):
            note.set_margin_start(12)
            note.set_margin_end(12)
        root.pack_start(note, False, False, 0)
        root.reorder_child(note, 1 if hasattr(root, "content") else 0)
        note.show()
        self.note = note

    def is_loading(self, page):
        """True while a page that loads in the background has not shown its first data."""
        controller = self.shell.pages[page][1]
        if page == "network":
            return getattr(controller, "state", None) is None and bool(getattr(controller, "busy", False))
        if page == "bluetooth":
            return bool(getattr(controller, "busy", False)) and getattr(controller, "state", None) is None
        return False

    def unavailable(self, entry, widget):
        """An optional control that is not present in the page's current state."""
        if entry["kind"] != "panel" or entry["page"] not in OPTIONAL_PAGES:
            return False
        if widget is None:
            return True
        if getattr(widget, "demiarch_holder", None) == entry["widget"] and not widget.get_children():
            return True
        root = self.shell.pages[entry["page"]][0]
        current = widget
        while current is not None and current is not root:
            if not current.get_visible():
                return True
            current = current.get_parent()
        return False

    def show_unavailable(self, entry):
        page = entry["page"]
        self.last_target = None
        if entry.get("fallback"):
            fallback = resolve(self.shell.search_index, entry["fallback"])
            widget = self.find(fallback) if fallback is not None else None
            if widget is not None:
                self.reveal(fallback, widget)
                self.show_note(page, f"{entry['label']} isn't available in the current tiling layout.")
                return
        self.show_note(page, f"{entry['label']} isn't available right now.")

    def jump(self, entry):
        import time
        self._cancel_jump()
        self.clear_highlight()
        self.clear_note()
        self.shell.search_jumped = True
        page = entry["page"]
        self.shell.show_page(page)
        started = time.monotonic()

        def settle(widget):
            loading = self.is_loading(page)
            if entry.get("fallback") and widget is None:
                self.show_unavailable(entry)
                return True
            if self.unavailable(entry, widget):
                if loading:
                    return False
                self.show_unavailable(entry)
                return True
            if widget is not None:
                self.reveal(entry, widget)
                return True
            return False

        def attempt():
            if self.shell.cleaned or self.shell.current != page:
                self.jump_source = None
                return False
            widget = self.find(entry)
            if settle(widget):
                self.jump_source = None
                return False
            elapsed = (time.monotonic() - started) * 1000
            if elapsed >= SEARCH_TIMEOUT_MS:
                self.jump_source = None
                self.shell.win.set_status(
                    f"Could not find {entry['label']} on this page", error=True)
                return False
            return True

        widget = self.find(entry)
        if widget is None:
            self.clear_local_filters(page)
            widget = self.find(entry)
        if not settle(widget):
            # Wait only when the page loads in the background or the target belongs to
            # an asynchronously built part of a page.
            if page in ASYNC_PAGES or entry["kind"] == "page":
                self.jump_source = self.GLib.timeout_add(100, attempt)
            else:
                self.last_target = None
                self.show_note(page, f"{entry['label']} isn't available right now.")
        return True

    def clear_local_filters(self, page):
        root = self.shell.pages[page][0]
        for w in self.sw._walk(root, self.Gtk):
            if isinstance(w, self.Gtk.SearchEntry) and w.get_text():
                w.set_text("")

    def find(self, entry):
        Gtk = self.Gtk
        if entry["page"] not in self.shell.pages:
            return None
        root = self.shell.pages[entry["page"]][0]
        if entry["kind"] == "page":
            title = getattr(root, "title", None)
            return title if isinstance(title, Gtk.Widget) else root
        if entry["kind"] == "panel":
            bind_panel(self.shell, self.sw, entry["page"])
        matches = []
        for w in self.sw._walk(root, Gtk):
            if entry["kind"] == "hyprland":
                if getattr(w, "demiarch_hyprland_key", None) == entry["widget"]:
                    matches.append(w)
            elif getattr(w, "demiarch_row_id", None) == entry["widget"]:
                matches.append(w)
        for w in matches:
            if getattr(w, "demiarch_holder", None) == entry["widget"]:
                if w.get_children():
                    return w
        return matches[0] if matches else None

    def reveal(self, entry, widget):
        Gtk, GLib = self.Gtk, self.GLib
        current = widget
        root = self.shell.pages[entry["page"]][0]
        while current is not None and current is not root:
            if not current.get_visible() or not current.get_child_visible():
                self.clear_local_filters(entry["page"])
                break
            current = current.get_parent()
        chain = [widget]
        parent = widget.get_parent()
        while parent is not None:
            chain.append(parent)
            parent = parent.get_parent()
        advanced = []
        for index in range(len(chain) - 2, -1, -1):
            child, parent = chain[index], chain[index + 1]
            if isinstance(parent, self.dg.AdvancedSection):
                advanced.append(parent)
            elif isinstance(parent, Gtk.Expander):
                parent.set_expanded(True)
            elif isinstance(parent, Gtk.Notebook):
                num = parent.page_num(child)
                if num >= 0:
                    parent.set_current_page(num)
            elif isinstance(parent, Gtk.Stack):
                parent.set_visible_child(child)
        for section in advanced:
            section.reveal_child(widget)
        self.last_target = widget
        widget.get_style_context().add_class("demiarch-search-highlight")
        self.highlighted = widget

        passes = {"n": 0}

        def after_layout():
            if self.shell.cleaned:
                return False
            self.scroll_to(widget)
            passes["n"] += 1
            if passes["n"] < 3:
                return True
            if not widget.get_can_focus():
                widget.set_can_focus(True)
            widget.grab_focus()
            return False

        GLib.timeout_add(60, after_layout)
        self.highlight_source = GLib.timeout_add(HIGHLIGHT_MS, self._highlight_done)

    def scroll_to(self, widget):
        scroll = self.dg.scrolled_ancestor(widget)
        while scroll is not None:
            coords = widget.translate_coordinates(scroll, 0, 0)
            if coords is not None:
                top = coords[1]
                height = widget.get_allocation().height
                adj = scroll.get_vadjustment()
                if top < 0:
                    value = adj.get_value() + top - 8
                elif top + height > adj.get_page_size():
                    value = (adj.get_value() + top + min(height, adj.get_page_size())
                             - adj.get_page_size() + 8)
                else:
                    value = adj.get_value()
                value = max(adj.get_lower(),
                            min(value, max(adj.get_lower(), adj.get_upper() - adj.get_page_size())))
                adj.set_value(value)
            scroll = self.dg.scrolled_ancestor(scroll)

    def _highlight_done(self):
        self.highlight_source = None
        self.clear_highlight()
        return False

    def clear_highlight(self):
        if self.highlight_source is not None:
            self.GLib.source_remove(self.highlight_source)
            self.highlight_source = None
        if self.highlighted is not None:
            self.highlighted.get_style_context().remove_class("demiarch-search-highlight")
            self.highlighted = None


def key_name(event):
    from gi.repository import Gdk
    return Gdk.keyval_name(event.keyval)


def bind_panel(shell, sw, page):
    """Give the panel rows named in PANEL_SETTINGS their demiarch_row_id, in the combined
    window only. Runs again before each jump because some panels rebuild their rows."""
    Gtk = shell.Gtk
    root = shell.pages[page][0]
    layout = shell.layouts.get(page)
    hypr = [ctl.widget for ctl in layout.hypr] if layout is not None else []

    def excluded(widget):
        while widget is not None:
            if widget in hypr:
                return True
            widget = widget.get_parent()
        return False

    widgets = list(sw._walk(root, Gtk))
    present = {getattr(w, "demiarch_row_id", None) for w in widgets}
    for setting, label, _description, _related in PANEL_SETTINGS.get(page, ()):
        if setting in present:
            continue
        for w in widgets:
            if not isinstance(w, Gtk.Label) or w.get_text() != label or excluded(w):
                continue
            parent = w.get_parent()
            target = w
            if isinstance(parent, Gtk.Box):
                children = parent.get_children()
                if (parent.get_orientation() == Gtk.Orientation.VERTICAL and len(children) == 2
                        and children[0] is w and all(isinstance(c, Gtk.Label) for c in children)):
                    grand = parent.get_parent()
                    target = grand if isinstance(grand, Gtk.Box) else parent
                elif (parent.get_orientation() == Gtk.Orientation.HORIZONTAL
                      and 1 < len(children) <= 4 and children[0] is w):
                    target = parent
            if getattr(target, "demiarch_row_id", None):
                target = w
            if getattr(target, "demiarch_row_id", None):
                continue
            target.demiarch_row_id = setting
            present.add(setting)
            break


_add_layout_manifest()
