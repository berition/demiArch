#!/usr/bin/env python3
"""Shared sort control for searchable desktop panels (demiArch #603).

The app launcher (app-launcher.py) and the Settings Hub menu (demiarch_menu.py, menu id
"settings") put the same sort button to the right of their search field. It offers
Alphabetical (the default), Most used and Most recent. The choice is saved per panel, and
each panel keeps its own launch counts and last-launch times, in
$XDG_STATE_HOME/demiarch/panel-sort.json (~/.local/state/demiarch/panel-sort.json).

In the app launcher, the sort orders the full list. While something is typed in its
search field, the launcher keeps its own search ranking, so the best match stays first
and Enter opens it. The Settings Hub only filters its list, so its search results keep
the chosen sort.
"""

import json
import os
import tempfile
import time

ALPHABETICAL = "alphabetical"
MOST_USED = "most-used"
MOST_RECENT = "most-recent"
SORT_MODES = (ALPHABETICAL, MOST_USED, MOST_RECENT)
SORT_LABELS = {
    ALPHABETICAL: "Alphabetical",
    MOST_USED: "Most used",
    MOST_RECENT: "Most recent",
}
DEFAULT_SORT = ALPHABETICAL

PANEL_LAUNCHER = "launcher"
PANEL_SETTINGS_HUB = "settings"


def state_path():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "demiarch", "panel-sort.json")


def _read(path=None):
    try:
        with open(path or state_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data, path=None):
    path = path or state_path()
    folder = os.path.dirname(path)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".panel-sort-", dir=folder)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, sort_keys=True)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def normalize_mode(mode):
    return mode if mode in SORT_MODES else DEFAULT_SORT


def load_sort(panel, path=None):
    """The saved sort mode of PANEL, or the default."""
    sorts = _read(path).get("sort")
    if not isinstance(sorts, dict):
        return DEFAULT_SORT
    return normalize_mode(sorts.get(panel))


def save_sort(panel, mode, path=None):
    data = _read(path)
    sorts = data.get("sort")
    if not isinstance(sorts, dict):
        sorts = {}
    sorts[panel] = normalize_mode(mode)
    data["sort"] = sorts
    return _write(data, path)


def _panel_usage(data, panel):
    usage = data.get("usage")
    entries = usage.get(panel) if isinstance(usage, dict) else None
    return entries if isinstance(entries, dict) else {}


def load_usage(panel, path=None):
    """{item id: {"count": int, "last": float}} recorded for PANEL."""
    return _panel_usage(_read(path), panel)


def record_use(panel, item_id, path=None, now=None):
    """Count one launch of ITEM_ID from PANEL and remember when it happened."""
    if not item_id:
        return False
    data = _read(path)
    usage = data.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    entries = usage.get(panel)
    if not isinstance(entries, dict):
        entries = {}
    entry = entries.get(item_id)
    count = entry.get("count", 0) if isinstance(entry, dict) else 0
    try:
        count = int(count)
    except (TypeError, ValueError):
        count = 0
    entries[str(item_id)] = {"count": count + 1, "last": float(time.time() if now is None else now)}
    usage[panel] = entries
    data["usage"] = usage
    return _write(data, path)


def _stats(usage, item_id):
    entry = usage.get(item_id) if usage else None
    if not isinstance(entry, dict):
        return 0, 0.0
    try:
        count = int(entry.get("count", 0))
    except (TypeError, ValueError):
        count = 0
    try:
        last = float(entry.get("last", 0.0))
    except (TypeError, ValueError):
        last = 0.0
    return count, last


def sort_items(items, mode, usage, key_fn, name_fn):
    """Return ITEMS ordered by MODE.

    KEY_FN gives an item's usage id, NAME_FN its display name. Alphabetical, and ties in
    the other modes, go by name (case-insensitive). Items never launched from the panel
    follow the launched ones in Most used and Most recent, by name.
    """
    mode = normalize_mode(mode)
    by_name = sorted(items, key=lambda it: str(name_fn(it)).casefold())
    if mode == MOST_USED:
        return sorted(by_name, key=lambda it: -_stats(usage, key_fn(it))[0])
    if mode == MOST_RECENT:
        return sorted(by_name, key=lambda it: -_stats(usage, key_fn(it))[1])
    return by_name


def _import_gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    return Gtk


def make_sort_button(panel, on_change, Gtk=None, search=None):
    """A sort button for PANEL. ON_CHANGE(mode) runs after a new choice is saved.

    SEARCH gets the keyboard focus whenever the popover closes.

    Returns the Gtk.MenuButton; its current mode is kept in .sort_mode.
    """
    Gtk = Gtk or _import_gtk()
    from gi.repository import Gdk, GLib

    button = Gtk.MenuButton()
    button.set_relief(Gtk.ReliefStyle.NONE)
    button.set_can_focus(False)
    button.get_style_context().add_class("demiarch-sort-button")
    icon = Gtk.Image.new_from_icon_name("view-sort-ascending-symbolic", Gtk.IconSize.MENU)
    button.add(icon)

    popover = Gtk.Popover.new(button)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.set_border_width(6)
    button.sort_mode = load_sort(panel)
    button.sort_radios = {}
    group = None
    guard = {"busy": False}

    def chosen(radio, mode):
        if guard["busy"] or not radio.get_active() or mode == button.sort_mode:
            return
        button.sort_mode = mode
        save_sort(panel, mode)
        button.set_tooltip_text("Sort: " + SORT_LABELS[mode])
        popover.popdown()
        on_change(mode)

    for mode in SORT_MODES:
        radio = Gtk.RadioButton.new_with_label_from_widget(group, SORT_LABELS[mode])
        if group is None:
            group = radio
        radio.connect("toggled", chosen, mode)
        button.sort_radios[mode] = radio
        box.pack_start(radio, False, False, 0)
    box.show_all()
    popover.add(box)
    button.set_popover(popover)

    def sync(*_):
        # Pick up a choice saved by an earlier instance of the panel.
        mode = load_sort(panel)
        button.sort_mode = mode
        guard["busy"] = True
        button.sort_radios[mode].set_active(True)
        guard["busy"] = False
        button.set_tooltip_text("Sort: " + SORT_LABELS[mode])

    button.connect("clicked", sync)
    button.refresh_sort = sync
    sync()

    nav = {"mode": button.sort_mode, "idle": None, "destroyed": False, "closing": False}

    def shown(*_):
        nav["closing"] = False
        nav["mode"] = button.sort_mode
        button.sort_radios[nav["mode"]].grab_focus()

    def restore_focus():
        if search is not None and not nav["destroyed"] and (
            nav["closing"] or not popover.get_visible()
        ):
            if button.get_toplevel().get_visible():
                search.grab_focus()

    def idle_restore():
        nav["idle"] = None
        restore_focus()
        return False

    def closed(*_):
        nav["closing"] = True
        if search is None or nav["destroyed"]:
            return
        restore_focus()
        # GTK restores its own focus after the closed signal; restore search after that.
        if nav["idle"] is None:
            nav["idle"] = GLib.idle_add(idle_restore)

    def destroyed(*_):
        nav["destroyed"] = True
        if nav["idle"] is not None:
            GLib.source_remove(nav["idle"])
            nav["idle"] = None

    def handle_key(event):
        """None when the popover is closed, otherwise whether the popover handled EVENT."""
        if nav["destroyed"] or nav["closing"] or not popover.get_visible():
            return None
        key = event.keyval
        modes = list(SORT_MODES)
        current = next((m for m in modes if button.sort_radios[m].is_focus()), nav["mode"])
        idx = modes.index(current)
        if key == Gdk.KEY_Escape:
            popover.popdown()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter, Gdk.KEY_space, Gdk.KEY_KP_Space):
            if current == button.sort_mode:
                popover.popdown()
            else:
                button.sort_radios[current].set_active(True)
            return True

        backward = key == Gdk.KEY_Tab and bool(
            getattr(event, "state", 0) & Gdk.ModifierType.SHIFT_MASK
        )
        target = None
        if backward or key in (
            Gdk.KEY_Up, Gdk.KEY_KP_Up, Gdk.KEY_Left, Gdk.KEY_KP_Left, Gdk.KEY_ISO_Left_Tab
        ):
            target = (idx - 1) % len(modes)
        elif key in (Gdk.KEY_Down, Gdk.KEY_KP_Down, Gdk.KEY_Right, Gdk.KEY_KP_Right, Gdk.KEY_Tab):
            target = (idx + 1) % len(modes)
        elif key in (Gdk.KEY_Home, Gdk.KEY_KP_Home, Gdk.KEY_Page_Up):
            target = 0
        elif key in (Gdk.KEY_End, Gdk.KEY_KP_End, Gdk.KEY_Page_Down):
            target = len(modes) - 1
        if target is not None:
            # Moving only changes focus; Enter or Space applies the choice.
            nav["mode"] = modes[target]
            button.sort_radios[nav["mode"]].grab_focus()
            return True
        return False

    popover.connect_after("show", shown)
    popover.connect("closed", closed)
    # Closing is animated; the popover hides only when the animation ends.
    popover.connect("hide", closed)
    popover.connect("key-press-event", lambda _w, event: bool(handle_key(event)))
    button.connect("destroy", destroyed)
    button.handle_sort_key = handle_key
    return button

SORT_BUTTON_CSS = """
.demiarch-sort-button {
  background: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
  padding: 2px 4px;
  margin: 0 0 0 4px;
  min-height: 0;
  min-width: 0;
}
"""
