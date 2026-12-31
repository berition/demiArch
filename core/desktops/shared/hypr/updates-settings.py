#!/usr/bin/env python3
"""Updates page of the combined Settings window (demiArch #661, part 4 of 7).

A light status page, not the updater. It shows the installed demiArch version, whether
updates are available according to the bar's cached update check, the release channel and
the automatic update schedule. Opening the page reads local files and runs only local
status commands; it never starts a network check. "Open Updater" starts the existing
updater the same way "settings.sh launch update" does. The channel is changed in the
existing Update channel window, opened from this page.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

COMMAND_TIMEOUT = 10


def updates_script():
    override = os.environ.get("DEMIARCH_UPDATES_SCRIPT")
    if override:
        return override
    for candidate in (
        os.path.join(os.path.dirname(HERE), "waybar", "updates.sh"),
        os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                     "waybar", "updates.sh"),
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def read_cache():
    """The bar's updates cache as a dict, or {} when there is none."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = os.path.join(base, "demiarch", "updates.cache")
    data = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                match = re.match(r"^([a-z_]+)=(.*)$", line.rstrip("\n"))
                if match:
                    data[match.group(1)] = match.group(2)
    except OSError:
        pass
    return data


def cached_show():
    """The bar JSON from "updates.sh show", read from the cache only.

    DEMIARCH_UPDATES_CACHE_ONLY=1 keeps show from starting a background refresh, so opening
    the page never reaches the network. Returns the parsed JSON, or {}.
    """
    script = updates_script()
    if not script:
        return {}
    env = dict(os.environ, DEMIARCH_UPDATES_CACHE_ONLY="1")
    try:
        res = subprocess.run(["bash", script, "show"], capture_output=True, text=True,
                             timeout=COMMAND_TIMEOUT, env=env, stdin=subprocess.DEVNULL)
        data = json.loads(res.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _count(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def update_status():
    """Installed version, availability and the cached counts."""
    import importlib.machinery
    import importlib.util
    version = ""
    try:
        loader = importlib.machinery.SourceFileLoader(
            "demiarch_updater_661", os.path.join(HERE, "demiarch-updater.py"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        version = mod.read_installed_version()
    except Exception:
        version = ""
    show = cached_show()
    cache = read_cache()
    checked = bool(cache.get("checked"))
    releases = _count(cache.get("release", "0"))
    state = cache.get("release_state") or ("behind" if releases > 0 else "current")
    if state == "behind" and version and cache.get("release_tag"):
        try:
            if mod._version_at_least(version, cache.get("release_tag")):
                state = "current"
                releases = 0
        except Exception:
            pass
    if not checked:
        summary = "Not checked yet"
    elif state == "behind" and releases > 0:
        latest = cache.get("release_tag") or ""
        summary = (f"{releases} newer demiArch release{'s' if releases != 1 else ''} available"
                   + (f" (latest {latest})" if latest else ""))
    elif state == "current":
        summary = "demiArch is up to date with the latest release"
    elif state == "dev":
        summary = "Development build: releases are not counted"
    else:
        summary = "Installed version unknown"
    checked_text = ""
    if checked:
        try:
            checked_text = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(cache["checked"])))
        except (TypeError, ValueError, OverflowError):
            checked_text = ""
    return {
        "version": version or "unknown",
        "summary": summary,
        "available": bool(checked and state == "behind" and releases > 0),
        "releases": releases,
        "packages": _count(cache.get("pacman", "0")),
        "aur": _count(cache.get("aur", "0")),
        "checked": checked_text,
        "bar_class": show.get("class", ""),
    }


def channel_info():
    """The current release channel, through the Update channel panel's own reader."""
    import importlib.machinery
    import importlib.util
    try:
        loader = importlib.machinery.SourceFileLoader(
            "demiarch_channel_settings_661", os.path.join(HERE, "channel-settings.py"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        data = mod.read_settings()
        current = data["current"]
        return {"current": current, "title": mod.channel_title(current),
                "description": mod.channel_description(current)}
    except Exception:
        return {"current": "unknown", "title": "Unknown", "description": ""}


def find_demiarch():
    override = os.environ.get("DEMIARCH_COMMAND")
    if override:
        return override
    real = os.path.realpath(__file__)
    candidate = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(real)))), "bin", "demiarch")
    if os.access(candidate, os.X_OK):
        return candidate
    import shutil
    return shutil.which("demiarch") or "/usr/local/bin/demiarch"


DAYS = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
        "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}


def schedule_text(schedule):
    if schedule == "default":
        return "Daily at midnight, plus a random delay of up to an hour"
    parts = schedule.split()
    if len(parts) == 2 and parts[0] == "daily":
        return f"Daily at {parts[1]}"
    if len(parts) == 3 and parts[0] == "weekly":
        return f"Weekly on {DAYS.get(parts[1], parts[1])} at {parts[2]}"
    return schedule


def schedule_info():
    """Automatic updates and their schedule, from "demiarch auto-update status --json"."""
    try:
        res = subprocess.run([find_demiarch(), "auto-update", "status", "--json"],
                             capture_output=True, text=True, timeout=COMMAND_TIMEOUT,
                             stdin=subprocess.DEVNULL)
        data = json.loads(res.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        data = {}
    if not isinstance(data, dict) or not data:
        return {"auto_update": "unknown", "schedule": "", "text": "Schedule unavailable"}
    auto = data.get("auto_update") or "off"
    schedule = data.get("schedule") or "default"
    text = schedule_text(schedule)
    if auto != "on":
        text = "Automatic updates are off. Saved schedule: " + text[0].lower() + text[1:]
    else:
        text = "Automatic updates are on: " + text[0].lower() + text[1:]
    return {"auto_update": auto, "schedule": schedule, "text": text,
            "timer": data.get("timer", ""), "last": data.get("last", "")}


def snapshot():
    return {"status": update_status(), "channel": channel_info(), "schedule": schedule_info()}


class UpdatesPage:
    def __init__(self, dg, Gtk, host):
        self.dg, self.Gtk = dg, Gtk
        self.win = host
        self.refresh_btn = host.add_header_button("Refresh", self.on_refresh, at_start=True)
        self.open_btn = host.add_header_button("Open Updater", self.on_open_updater, suggested=True)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll.add(body)
        host.content.pack_start(scroll, True, True, 0)

        card, rows = self._card(body, "demiArch")
        self.version_label = self._row(rows, "Installed version")
        self.status_label = self._row(rows, "Updates")
        self.checked_label = self._row(rows, "Last checked")
        self.packages_label = self._row(rows, "System packages")

        card, rows = self._card(body, "Release channel")
        card.demiarch_row_id = "updates-channel"  # Settings window Advanced (#661)
        self.channel_label = self._row(rows, "Channel")
        self.channel_desc = Gtk.Label(label="", xalign=0)
        self.channel_desc.set_line_wrap(True)
        dg.style(self.channel_desc, "demiarch-empty")
        rows.pack_start(self.channel_desc, False, False, 0)
        line = Gtk.Box(spacing=8)
        self.channel_btn = Gtk.Button(label="Open Update channel")
        self.channel_btn.connect("clicked", self.on_open_channel)
        line.pack_start(self.channel_btn, False, False, 0)
        rows.pack_start(line, False, False, 0)

        card, rows = self._card(body, "Automatic updates")
        self.schedule_label = Gtk.Label(label="", xalign=0)
        self.schedule_label.set_line_wrap(True)
        rows.pack_start(self.schedule_label, False, False, 0)

        note = Gtk.Label(
            label="Updates are installed in the demiArch Updater. This page only shows the "
                  "last saved update check.",
            xalign=0)
        note.set_line_wrap(True)
        dg.style(note, "demiarch-empty")
        body.pack_start(note, False, False, 0)
        self.reload()

    def _card(self, parent, title):
        Gtk, dg = self.Gtk, self.dg
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        dg.style(card, "demiarch-card")
        label = Gtk.Label(label=title, xalign=0)
        dg.style(label, "name")
        card.pack_start(label, False, False, 0)
        parent.pack_start(card, False, False, 0)
        return card, card

    def _row(self, card, name):
        Gtk = self.Gtk
        row = Gtk.Box(spacing=12)
        left = Gtk.Label(label=name, xalign=0)
        left.set_size_request(160, -1)
        value = Gtk.Label(label="", xalign=0)
        value.set_line_wrap(True)
        row.pack_start(left, False, False, 0)
        row.pack_start(value, True, True, 0)
        card.pack_start(row, False, False, 0)
        return value

    def reload(self):
        data = snapshot()
        self.data = data
        status = data["status"]
        self.version_label.set_text(status["version"])
        self.status_label.set_text(status["summary"])
        self.checked_label.set_text(status["checked"] or "Never")
        self.packages_label.set_text(
            f"{status['packages']} system, {status['aur']} vetted AUR")
        channel = data["channel"]
        self.channel_label.set_text(channel["title"])
        self.channel_desc.set_text(channel["description"])
        self.schedule_label.set_text(data["schedule"]["text"])
        return data

    def on_refresh(self, _btn=None):
        self.reload()
        self.win.set_status("Update status refreshed from the saved check")

    def _launch(self, command, what):
        try:
            subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as err:
            self.win.set_status(f"Could not open {what}: {err}", error=True)

    def on_open_updater(self, _btn=None):
        # The same command as "settings.sh launch update".
        self._launch(["bash", os.path.join(HERE, "settings.sh"), "launch", "update"], "the updater")

    def on_open_channel(self, _btn=None):
        self._launch(["bash", os.path.join(HERE, "channel.sh"), "settings"], "Update channel")


def main(argv):
    if "--dump" in argv[1:]:
        print(json.dumps(snapshot(), indent=2))
        return 0
    print("updates-settings.py: this page opens inside the Settings window (settings.sh window update)",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
