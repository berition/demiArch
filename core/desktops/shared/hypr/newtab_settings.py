"""Inline Brave Origin new-tab switch for Settings -> Apps."""
import importlib.util
import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
TOOLBOX = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))


def current():
    path = os.path.join(os.path.expanduser("~"), ".config", "demiarch", "newtab.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("enabled", True) is not False
    except (OSError, ValueError, AttributeError):
        return True


def load_askpass():
    path = os.path.join(HERE, "ly-settings.py")
    if not os.path.isfile(path):
        path = os.path.join("/usr/local/lib/demiarch", "desktops", "shared", "hypr", "ly-settings.py")
    spec = importlib.util.spec_from_file_location("demiarch_ly_askpass", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_elevated(on, password):
    """Run the CLI; sudo receives the password only through the private askpass socket."""
    ly = load_askpass()
    secret = [password]
    rejected = [False]

    def answer(_prompt, respond):
        if secret[0] is None:
            rejected[0] = True
            respond(False)
        else:
            value = secret[0]
            secret[0] = None
            respond(True, value)

    server = ly.AskpassIpcServer(answer)
    wrapper = None
    try:
        wrapper = ly.create_askpass_wrapper(server.socket_path)
        env = dict(os.environ)
        env["SUDO_ASKPASS"] = wrapper
        env["HOME"] = os.path.expanduser("~")
        result = subprocess.run(
            [sys.executable or "python3", os.path.join(TOOLBOX, "packages", "browser", "newtab", "newtab.py"),
             "on" if on else "off", "--gui"],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
        if rejected[0]:
            return False, "Wrong password. Nothing was changed; try again."
        lines = ((result.stderr if result.returncode else result.stdout) or "").strip().splitlines()
        return result.returncode == 0, ("Themed new-tab page: " + ("on" if on else "off")
                                        + ". Restart Brave to apply."
                                        if result.returncode == 0 else
                                        (lines[-1] if lines else "Could not change the new-tab page."))
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    finally:
        secret[0] = None
        server.close()
        ly.cleanup_askpass_wrapper(wrapper)


def build_row(owner, card):
    Gtk, GLib, dg = owner.Gtk, owner.GLib, owner.dg
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    row = Gtk.Box(spacing=8)
    label = Gtk.Label(label="Themed new-tab page", xalign=0)
    row.pack_start(label, True, True, 0)
    switch = Gtk.Switch()
    switch.set_valign(Gtk.Align.CENTER)
    switch.set_active(current())
    switch.set_tooltip_text("Use the wallpaper-colored page for Brave Origin's homepage and new tabs")
    row.pack_end(switch, False, False, 0)
    box.pack_start(row, False, False, 0)

    auth = Gtk.Box(spacing=6)
    auth.set_no_show_all(True)
    entry = Gtk.Entry()
    entry.set_visibility(False)
    entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    entry.set_placeholder_text("Password")
    apply = Gtk.Button(label="Apply")
    dg.style(apply, "suggested-action")
    cancel = Gtk.Button(label="Cancel")
    auth.pack_start(entry, True, True, 0)
    auth.pack_start(apply, False, False, 0)
    auth.pack_start(cancel, False, False, 0)
    box.pack_start(auth, False, False, 0)

    status = Gtk.Label(xalign=0)
    status.set_line_wrap(True)
    status.set_no_show_all(True)
    dg.style(status, "demiarch-status")
    box.pack_start(status, False, False, 0)
    state = {"sync": False, "busy": False, "destroyed": False}

    def sync():
        state["sync"] = True
        switch.set_active(current())
        state["sync"] = False

    def close_prompt():
        entry.set_text("")
        auth.hide()

    def toggled(widget, _param):
        if state["sync"]:
            return
        if widget.get_active() == current():
            close_prompt()
            return
        status.hide()
        auth.set_no_show_all(False)
        auth.show_all()
        auth.set_no_show_all(True)
        entry.grab_focus()

    def cancelled(_button):
        if not state["busy"]:
            close_prompt()
            sync()
            status.hide()

    def submitted(*_args):
        if state["busy"]:
            return
        password = entry.get_text()
        if not password:
            entry.grab_focus()
            return
        entry.set_text("")
        on = switch.get_active()
        state["busy"] = True
        for widget in (switch, entry, apply, cancel):
            widget.set_sensitive(False)
        status.set_text("Applying…")
        status.show()

        def finish(ok, message):
            state["busy"] = False
            if state["destroyed"]:
                return False
            for widget in (switch, entry, apply, cancel):
                widget.set_sensitive(True)
            if ok:
                close_prompt()
                sync()
            else:
                entry.grab_focus()
            status.set_text(message)
            status.show()
            return False

        def work():
            try:
                ok, message = run_elevated(on, password)
            except Exception as exc:  # keep the window usable if the helper cannot load
                ok, message = False, f"Could not change the new-tab page: {exc}"
            GLib.idle_add(finish, ok, message)

        threading.Thread(target=work, daemon=True).start()

    def destroyed(*_args):
        state["destroyed"] = True
        entry.set_text("")

    switch.connect("notify::active", toggled)
    entry.connect("activate", submitted)
    apply.connect("clicked", submitted)
    cancel.connect("clicked", cancelled)
    box.connect("destroy", destroyed)
    card.pack_start(box, False, False, 0)
    owner.controls.append(switch)
    return box
