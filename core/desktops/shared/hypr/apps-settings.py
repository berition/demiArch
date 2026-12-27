#!/usr/bin/env python3
"""Apps manager: a native GTK3 window in the dA Settings Hub (demiArch #407).

Lists demiArch's optional integrated apps (Brave Origin, Grok Bot, Files, btop, Neovim,
Spotify, Vesktop, Steam) with each one's state:
  Not installed   the app is not on this machine
  User managed    installed, but demiArch does not manage it
  Installed       installed and managed by demiArch

Not installed apps get an Install button, which installs them through demiArch's normal
setup and theming. Installed apps get a "dA managed" switch: on means demiArch manages the
app, off releases it without uninstalling it.

Every read and change goes through "demiarch apps", so the window and the command line
behave the same. Changes run on a background thread with the themed sudo password prompt,
so the window never freezes, and every control is disabled while one is running.

  apps-settings.py          the Apps window
  apps-settings.py --dump   print the app states as JSON (no display needed)
"""
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
TOOLBOX = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))

STATE_LABELS = {
    "not-installed": "Not installed",
    "user-managed": "User managed",
    "installed": "Installed",
}

APP_DESCRIPTIONS = {
    "brave-origin": "Brave Origin browser, with its toolbar in the wallpaper colors.",
    "grok-bot": "The Grok Bot app, kept up to date by demiArch.",
    "nautilus": "GNOME Files, the file manager.",
    "btop": "The btop system monitor, in the wallpaper colors.",
    "nvim": "Neovim, set up like berition, in the wallpaper colors.",
    "spotify": "Spotify, themed by Spicetify in the wallpaper colors.",
    "vesktop": "Vesktop (Discord), with the midnight theme in the wallpaper colors.",
    "steam": "Steam, with Millennium and Material-Theme in the wallpaper colors.",
}


def find_demiarch():
    override = os.environ.get("DEMIARCH_COMMAND")
    if override:
        return override
    candidate = os.path.join(TOOLBOX, "bin", "demiarch")
    if os.access(candidate, os.X_OK):
        return candidate
    return shutil.which("demiarch") or "/usr/local/bin/demiarch"


def run_apps(args, timeout=60, env=None):
    return subprocess.run(
        [find_demiarch(), "apps", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        stdin=subprocess.DEVNULL,
    )


def read_status():
    """The "demiarch apps status --json" data, or an error string."""
    try:
        res = run_apps(["status", "--json"])
    except (OSError, subprocess.SubprocessError) as exc:
        return {"apps": [], "error": f"Could not read the app list: {exc}"}
    try:
        data = json.loads(res.stdout or "")
    except ValueError:
        lines = (res.stderr or res.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else "demiarch apps is not available"
        return {"apps": [], "error": f"Could not read the app list: {detail}"}
    if not isinstance(data, dict) or not isinstance(data.get("apps"), list):
        return {"apps": [], "error": "Could not read the app list"}
    return data


def last_line(res):
    lines = (res.stderr or "").strip().splitlines() or (res.stdout or "").strip().splitlines()
    return lines[-1] if lines else ""


def create_askpass_wrapper(env=None):
    """A private 0700 SUDO_ASKPASS wrapper that opens the themed updater password dialog.

    sudo's env_reset can strip the display variables, so they are written into the wrapper.
    """
    src_env = os.environ if env is None else env
    tmp_dir = tempfile.mkdtemp(prefix="demiarch-askpass-")
    os.chmod(tmp_dir, 0o700)
    wrapper = os.path.join(tmp_dir, "askpass.sh")
    lines = ["#!/usr/bin/env bash", "set -euo pipefail"]
    for key in (
        "WAYLAND_DISPLAY",
        "DISPLAY",
        "XDG_RUNTIME_DIR",
        "XDG_CONFIG_HOME",
        "HOME",
        "DBUS_SESSION_BUS_ADDRESS",
    ):
        if src_env.get(key):
            lines.append(f"export {key}={shlex.quote(src_env[key])}")
    updater = os.path.join(HERE, "demiarch-updater.py")
    lines.append(
        f"exec {shlex.quote(sys.executable or 'python3')} {shlex.quote(updater)} --askpass \"$@\""
    )
    with open(wrapper, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(wrapper, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    return wrapper


def cleanup_askpass_wrapper(wrapper):
    if not wrapper:
        return
    try:
        parent = os.path.dirname(wrapper)
        if os.path.exists(wrapper):
            os.unlink(wrapper)
        if parent and os.path.basename(parent).startswith("demiarch-askpass-"):
            os.rmdir(parent)
    except OSError:
        pass


class AppsSettings:
    def __init__(self, dg, Gtk, GLib):
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.busy = False
        self.rows = {}
        self.controls = []
        self.win = dg.SettingsWindow(
            "Apps",
            680,
            720,
            subtitle="Install optional apps and choose which ones demiArch manages",
        )
        self.refresh_btn = self.win.add_header_button("Refresh", self.on_refresh)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)
        self.win.content.pack_start(scroll, True, True, 0)

        # Intro card: text only, so the first app card below starts with its own header row.
        intro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        dg.style(intro, "demiarch-card")
        title = Gtk.Label(label="demiArch apps", xalign=0)
        dg.style(title, "name")
        intro.pack_start(title, False, False, 0)
        note = Gtk.Label(
            label=(
                "Not installed apps can be installed here with demiArch's setup and theming. "
                "For an installed app, dA managed on means demiArch keeps its setup and "
                "theming up to date. Turning it off makes the app user managed: it stays "
                "installed, and demiArch leaves it alone."
            ),
            xalign=0,
        )
        note.set_line_wrap(True)
        note.set_max_width_chars(64)
        dg.style(note, "demiarch-empty")
        intro.pack_start(note, False, False, 0)
        box.pack_start(intro, False, False, 0)

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.pack_start(self.list_box, False, False, 0)
        self.reload()

    # ── rendering ────────────────────────────────────────────────────────────────────
    def reload(self):
        Gtk, dg = self.Gtk, self.dg
        data = read_status()
        self.data = data
        for child in list(self.list_box.get_children()):
            self.list_box.remove(child)
        self.rows = {}
        self.controls = []
        apps = data.get("apps") or []
        if not apps:
            empty = Gtk.Label(label=data.get("error") or "No demiArch apps were found", xalign=0)
            empty.set_line_wrap(True)
            dg.style(empty, "demiarch-empty")
            self.list_box.pack_start(empty, False, False, 0)
        for app in apps:
            self.list_box.pack_start(self.app_card(app), False, False, 0)
        self.list_box.show_all()
        self.set_controls_sensitive(not self.busy)

    def app_card(self, app):
        """One app: name, state badge and its control on the header row, description below.

        The control sits in the header, never at the bottom edge, so neighbouring cards
        never put two identical controls against each other.
        """
        Gtk, dg = self.Gtk, self.dg
        app_id = app.get("id", "")
        state = app.get("state", "not-installed")
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        dg.style(card, "demiarch-card")

        head = Gtk.Box(spacing=10)
        name = Gtk.Label(label=app.get("name") or app_id, xalign=0)
        dg.style(name, "name")
        head.pack_start(name, False, False, 0)
        badge = Gtk.Label(label=STATE_LABELS.get(state, state))
        badge.set_valign(Gtk.Align.CENTER)
        dg.style(badge, "demiarch-badge")
        head.pack_start(badge, False, False, 0)

        control = None
        if state == "not-installed":
            control = Gtk.Button(label="Install")
            dg.style(control, "suggested-action")
            control.connect("clicked", self.on_install, app_id)
        else:
            group = Gtk.Box(spacing=8)
            label = Gtk.Label(label="dA managed")
            group.pack_start(label, False, False, 0)
            control = Gtk.Switch()
            control.set_active(state == "installed")
            control.set_valign(Gtk.Align.CENTER)
            control.connect("notify::active", self.on_managed_toggled, app_id)
            group.pack_start(control, False, False, 0)
            head.pack_end(group, False, False, 0)
        if state == "not-installed":
            head.pack_end(control, False, False, 0)
        control.set_valign(Gtk.Align.CENTER)
        self.controls.append(control)
        card.pack_start(head, False, False, 0)

        desc = Gtk.Label(label=APP_DESCRIPTIONS.get(app_id, ""), xalign=0)
        desc.set_line_wrap(True)
        desc.set_max_width_chars(44)
        dg.style(desc, "demiarch-empty")
        card.pack_start(desc, False, False, 0)

        self.rows[app_id] = {"state": state, "control": control, "badge": badge, "card": card}
        return card

    def set_controls_sensitive(self, sensitive):
        self.refresh_btn.set_sensitive(sensitive)
        for control in self.controls:
            control.set_sensitive(sensitive)

    # ── actions ──────────────────────────────────────────────────────────────────────
    def on_refresh(self, _btn=None):
        if self.busy:
            return
        self.reload()
        self.win.set_status("App list refreshed")

    def on_install(self, _btn, app_id):
        self.start_change("install", app_id)

    def on_managed_toggled(self, switch, _pspec, app_id):
        if self.busy:
            return
        row = self.rows.get(app_id) or {}
        want = switch.get_active()
        if want == (row.get("state") == "installed"):
            return
        self.start_change("manage" if want else "unmanage", app_id)

    def start_change(self, action, app_id):
        if self.busy:
            return
        self.busy = True
        self.set_controls_sensitive(False)
        name = next(
            (a.get("name") for a in self.data.get("apps", []) if a.get("id") == app_id),
            app_id,
        )
        verbs = {"install": "Installing", "manage": "Taking over", "unmanage": "Releasing"}
        self.win.set_status(f"{verbs[action]} {name}…")
        env = dict(os.environ)
        wrapper = None
        if not env.get("SUDO_ASKPASS"):
            try:
                wrapper = create_askpass_wrapper(env)
                env["SUDO_ASKPASS"] = wrapper
            except OSError:
                wrapper = None

        def worker():
            rc, err = 1, ""
            try:
                res = run_apps([action, app_id], timeout=3600, env=env)
                rc = res.returncode
                err = last_line(res)
            except subprocess.TimeoutExpired:
                err = "timed out"
            except (OSError, subprocess.SubprocessError) as exc:
                err = str(exc)
            self.GLib.idle_add(self.finish_change, action, app_id, name, rc, err, wrapper)

        threading.Thread(target=worker, daemon=True).start()

    def finish_change(self, action, app_id, name, rc, err, wrapper):
        cleanup_askpass_wrapper(wrapper)
        self.busy = False
        self.reload()
        state = (self.rows.get(app_id) or {}).get("state")
        expected = {"install": "installed", "manage": "installed", "unmanage": "user-managed"}[action]
        if rc == 0 and state == expected:
            done = {
                "install": f"{name} is installed and managed by demiArch",
                "manage": f"{name} is managed by demiArch",
                "unmanage": f"{name} is user managed now and stays installed",
            }[action]
            self.win.set_status(done)
        else:
            detail = f": {err}" if err else ""
            verb = {"install": "install", "manage": "manage", "unmanage": "release"}[action]
            self.win.set_status(f"Could not {verb} {name}{detail}", error=True)
        return False


def main(argv):
    if "--dump" in argv[1:]:
        print(json.dumps(read_status(), indent=2))
        return 0
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError) as err:
        print(
            f"apps-settings.py: GTK3 is not available ({err}); use demiarch apps instead",
            file=sys.stderr,
        )
        return 1
    dg.init()
    app = AppsSettings(dg, Gtk, GLib)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
