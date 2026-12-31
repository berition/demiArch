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

Installed apps that come with a bundled config (Neovim, btop) also get a "Sync config"
button, which replaces the app's config with the one bundled in this release (demiArch
#594). It first runs "demiarch apps sync APP --dry-run" and, when that would replace the
current config, asks in the card before anything changes. The current config is backed up
to a new timestamped folder under ~/.local/state/demiarch/backups/ first, and the status
line shows where.

Every read and change goes through "demiarch apps", so the window and the command line
behave the same. Changes run on a background thread, so the window never freezes, and every
control is disabled while one is running.

When a change needs the sudo password, sudo asks this window through SUDO_ASKPASS, and the
window shows the password prompt inline inside the app's own card instead of opening a
separate authentication window (demiArch #478). The password travels back to sudo over a
private 0600 Unix socket and sudo's own askpass pipe, never through arguments, the
environment, files or logs. While a change runs, the card shows a pulsing progress bar.

  apps-settings.py                          the Apps window
  apps-settings.py --focus assistant        the Apps window scrolled to Local AI assistant
  apps-settings.py --dump                   print the app states as JSON (no display needed)
  apps-settings.py --askpass-ipc [PROMPT]   SUDO_ASKPASS helper used by the Apps window
"""
import importlib.util
import json
import os
import shlex
import shutil
import socket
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
    "nvim": "Neovim with demiArch config, in the wallpaper colors.",
    "spotify": "Spotify, themed by Spicetify in the wallpaper colors.",
    "vesktop": "Vesktop (Discord), with the midnight theme in the wallpaper colors.",
    "steam": "Steam, with Millennium and Material-Theme in the wallpaper colors.",
}


def assistant_helper_missing():
    """True when the python-mcp package used to change settings is absent."""
    importlib.invalidate_caches()
    try:
        return importlib.util.find_spec("mcp") is None
    except (ImportError, ValueError):
        return True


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


def create_askpass_wrapper(env=None, ipc_socket=None):
    """A private 0700 SUDO_ASKPASS wrapper that asks this window for the password over the
    private Unix socket ipc_socket (apps-settings.py --askpass-ipc).

    The socket path is not a secret. The password itself never goes into the wrapper.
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
    lines.append(f"export DEMIARCH_APPS_ASKPASS_SOCKET={shlex.quote(ipc_socket or '')}")
    lines.append(
        f"exec {shlex.quote(sys.executable or 'python3')} "
        f"{shlex.quote(os.path.realpath(__file__))} --askpass-ipc \"$@\""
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


class AskpassIpcServer:
    """Private 0700/0600 Unix socket server that answers SUDO_ASKPASS requests.

    Each request waits until the window answers it (password submitted or cancelled).
    The password is kept in memory only and is never written to disk, arguments,
    environment variables or logs.
    """

    def __init__(self, on_request):
        self._on_request = on_request
        self._lock = threading.Lock()
        self._closed = False
        self._pending = []
        self.tmp_dir = tempfile.mkdtemp(prefix="demiarch-apps-askpass-")
        os.chmod(self.tmp_dir, 0o700)
        self.socket_path = os.path.join(self.tmp_dir, "askpass.sock")
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.socket_path)
        os.chmod(self.socket_path, 0o600)
        self._sock.listen(4)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._closed:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn):
        try:
            conn.settimeout(5.0)
            chunks = []
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data or sum(len(c) for c in chunks) > 16384:
                    break
            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            prompt = ""
            if raw:
                try:
                    req = json.loads(raw.splitlines()[0])
                    if isinstance(req, dict):
                        prompt = str(req.get("prompt") or "")
                except ValueError:
                    prompt = ""

            done = threading.Event()
            reply = {"ok": False, "password": ""}
            state = {"answered": False}

            def respond(ok, password=""):
                with self._lock:
                    if state["answered"]:
                        return
                    state["answered"] = True
                    reply["ok"] = bool(ok)
                    reply["password"] = str(password) if ok else ""
                    if respond in self._pending:
                        self._pending.remove(respond)
                done.set()

            with self._lock:
                closed = self._closed
                if not closed:
                    self._pending.append(respond)
            if closed:
                respond(False)
            else:
                try:
                    self._on_request(prompt, respond)
                except Exception:
                    respond(False)

            while not done.wait(0.1):
                if self._closed:
                    respond(False)
                    break

            payload = json.dumps({
                "ok": bool(reply["ok"]),
                "password": reply["password"] if reply["ok"] else "",
            }) + "\n"
            reply["password"] = ""
            conn.sendall(payload.encode("utf-8"))
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def cancel_pending(self):
        """Answer every waiting request with a cancel."""
        with self._lock:
            pending = list(self._pending)
        for respond in pending:
            respond(False)

    def close(self):
        with self._lock:
            self._closed = True
            pending = list(self._pending)
        for respond in pending:
            respond(False)
        try:
            self._sock.close()
        except OSError:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout=1.0)
        try:
            if os.path.exists(self.socket_path):
                os.unlink(self.socket_path)
            if os.path.isdir(self.tmp_dir):
                os.rmdir(self.tmp_dir)
        except OSError:
            pass


def run_askpass_ipc(socket_path, prompt_text=None):
    """SUDO_ASKPASS helper: ask the Apps window and print the password for sudo."""
    if not socket_path:
        return 1
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(600.0)
            s.connect(socket_path)
            s.sendall((json.dumps({"prompt": prompt_text or ""}) + "\n").encode("utf-8"))
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                data = s.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data:
                    break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return 1
        resp = json.loads(raw.splitlines()[0])
        if isinstance(resp, dict) and resp.get("ok"):
            sys.stdout.write(str(resp.get("password", "")) + "\n")
            sys.stdout.flush()
            return 0
    except (OSError, ValueError):
        return 1
    return 1


class AppsSettings:
    def __init__(self, dg, Gtk, GLib, host=None):
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.busy = False
        self.closed = False
        self.rows = {}
        self.controls = []
        self.active_app = None
        self.active_action = None
        self.askpass_server = None
        self.askpass_wrapper = None
        self.auth_respond = None
        self.auth_app = None
        self.auth_attempts = 0
        self.auth_cancelled = False
        self.assistant_switch = None
        self.assistant_enabled = False
        self._syncing_assistant = False
        self.pulse_source = 0
        self.pulse_count = 0
        self.proc = None
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow(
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
        self.win.connect("destroy", self.on_destroy)
        self.reload()

    # ── rendering ────────────────────────────────────────────────────────────────────
    def reload(self):
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.list_box)):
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
            self.list_box.pack_start(self.assistant_card(data.get("assistant") or {}), False, False, 0)
            self.list_box.show_all()
            self.set_controls_sensitive(not self.busy)


    def assistant_card(self, info):
        """Local AI assistant (#610): a real on/off switch, and a confirmed uninstall."""
        Gtk, dg = self.Gtk, self.dg
        enabled = bool(info.get("enabled"))
        model = info.get("model") or ""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        dg.style(card, "demiarch-card")
        head = Gtk.Box(spacing=10)
        name = Gtk.Label(label="Local AI assistant", xalign=0)
        dg.style(name, "name")
        head.pack_start(name, False, False, 0)
        badge = Gtk.Label(label="On" if enabled else "Off")
        dg.style(badge, "demiarch-badge")
        head.pack_start(badge, False, False, 0)
        group = Gtk.Box(spacing=8)
        group.pack_start(Gtk.Label(label="On"), False, False, 0)
        switch = Gtk.Switch()
        switch.set_active(enabled)
        switch.set_valign(Gtk.Align.CENTER)
        switch.connect("notify::active", self.on_assistant_toggled)
        self.assistant_switch = switch
        self.assistant_enabled = bool(enabled)
        group.pack_start(switch, False, False, 0)
        head.pack_end(group, False, False, 0)
        uninstall = Gtk.Button(label="Uninstall")
        uninstall.demiarch_row_id = "apps-assistant-uninstall"  # Settings window Advanced (#661)
        uninstall.connect("clicked", self.on_assistant_uninstall)
        head.pack_end(uninstall, False, False, 0)
        card.pack_start(head, False, False, 0)
        self.assistant_confirm = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.assistant_confirm.set_no_show_all(True)
        confirm_row = Gtk.Box(spacing=8)
        confirm_row.pack_start(Gtk.Label(label="Remove the assistant and what it installed?", xalign=0), True, True, 0)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.hide_assistant_confirm())
        confirm = Gtk.Button(label="Uninstall")
        confirm.connect("clicked", self.on_assistant_uninstall_confirm)
        confirm_row.pack_end(confirm, False, False, 0)
        confirm_row.pack_end(cancel, False, False, 0)
        self.assistant_confirm.pack_start(confirm_row, False, False, 0)
        self.assistant_models = Gtk.CheckButton(label="Also delete downloaded models")
        self.assistant_models.set_active(False)
        self.assistant_confirm.pack_start(self.assistant_models, False, False, 0)
        card.pack_start(self.assistant_confirm, False, False, 0)

        auth_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        auth_box.set_no_show_all(True)
        auth_prompt = Gtk.Label(label="Enter your password to allow this change:", xalign=0)
        auth_prompt.set_line_wrap(True)
        auth_box.pack_start(auth_prompt, False, False, 0)
        auth_entry = Gtk.Entry()
        auth_entry.set_visibility(False)
        auth_entry.set_invisible_char("\u2022")
        auth_entry.set_placeholder_text("Password")
        auth_entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        auth_entry.connect("activate", self.on_auth_submit)
        auth_box.pack_start(auth_entry, False, False, 0)
        auth_error = Gtk.Label(label="", xalign=0)
        auth_error.set_line_wrap(True)
        auth_error.set_no_show_all(True)
        dg.style(auth_error, "demiarch-status")
        auth_error.get_style_context().add_class("error")
        auth_box.pack_start(auth_error, False, False, 0)
        auth_actions = Gtk.Box(spacing=8)
        auth_actions.set_halign(Gtk.Align.END)
        auth_cancel = Gtk.Button(label="Cancel")
        auth_cancel.connect("clicked", self.on_auth_cancel)
        auth_ok = Gtk.Button(label="Authenticate")
        dg.style(auth_ok, "suggested-action")
        auth_ok.connect("clicked", self.on_auth_submit)
        auth_actions.pack_start(auth_cancel, False, False, 0)
        auth_actions.pack_start(auth_ok, False, False, 0)
        auth_box.pack_start(auth_actions, False, False, 0)
        card.pack_start(auth_box, False, False, 0)
        self.assistant_auth = {
            "auth_box": auth_box,
            "auth_entry": auth_entry,
            "auth_error": auth_error,
            "auth_prompt": auth_prompt,
            "progress_label": Gtk.Label(label=""),
        }
        desc = Gtk.Label(
            label="Optional local assistant. Turning it off keeps the downloaded model."
            + (f" Model: {model}." if model else ""),
            xalign=0,
        )
        desc.set_line_wrap(True)
        dg.style(desc, "demiarch-empty")
        card.pack_start(desc, False, False, 0)
        self.controls.extend([switch, uninstall])
        self.assistant_install = None
        if enabled and assistant_helper_missing():
            helper_row = Gtk.Box(spacing=8)
            helper_text = Gtk.Label(
                label="The assistant can't change settings yet because a helper isn't installed.",
                xalign=0)
            helper_text.set_line_wrap(True)
            install = Gtk.Button(label="Install")
            dg.style(install, "suggested-action")
            install.connect("clicked", self.on_assistant_install)
            helper_row.pack_start(helper_text, True, True, 0)
            helper_row.pack_end(install, False, False, 0)
            card.pack_start(helper_row, False, False, 0)
            self.assistant_install = install
            self.controls.append(install)
        self.assistant_entry = card
        return card

    def sync_assistant_switch(self, active):
        """Set the assistant switch to match real state without re-triggering on_assistant_toggled."""
        sw = getattr(self, "assistant_switch", None)
        if sw is None or bool(sw.get_active()) == bool(active):
            return
        self._syncing_assistant = True
        try:
            sw.set_active(bool(active))
        finally:
            self._syncing_assistant = False

    def on_assistant_toggled(self, switch, _param):
        if self.busy or self._syncing_assistant:
            return
        self.run_assistant("on" if switch.get_active() else "off")

    def on_assistant_install(self, _button):
        if self.busy:
            return
        self.run_assistant("install")

    def hide_assistant_confirm(self):
        self.assistant_confirm.hide()
        self.assistant_confirm.set_no_show_all(True)
        if getattr(self, "assistant_models", None) is not None:
            self.assistant_models.set_active(False)

    def on_assistant_uninstall(self, _button):
        if self.busy:
            return
        self.assistant_models.set_active(False)
        self.assistant_confirm.set_no_show_all(False)
        self.assistant_confirm.show_all()
        self.scroll_widget_into_view(self.assistant_confirm)

    def on_assistant_uninstall_confirm(self, _button):
        delete_models = bool(self.assistant_models.get_active())
        self.hide_assistant_confirm()
        self.run_assistant("uninstall", yes=True, delete_models=delete_models)

    def scroll_widget_into_view(self, widget, focus=None):
        """Scroll the Apps list so widget and its buttons are inside the visible area.

        Newly shown widgets (assistant confirm, inline password box) start unallocated at
        (0, 0), so translating their coordinates before size-allocate would jump the
        vadjustment to 0. Wait for a real allocation first, and defer focus until then.
        """
        if self.closed or widget is None:
            return

        def do_scroll():
            if self.closed or widget is None or not widget.get_visible():
                return False
            alloc = widget.get_allocation()
            if not widget.get_mapped() or alloc.height <= 1 or alloc.y < 0:
                return False
            scroll = self.dg.scrolled_ancestor(widget)
            if scroll is None:
                return False
            child = scroll.get_child()
            content = child.get_child() if isinstance(child, self.Gtk.Viewport) else child
            if content is None:
                return False
            top = widget.translate_coordinates(content, 0, 0)
            bottom = widget.translate_coordinates(content, 0, alloc.height)
            if top is None or bottom is None or (top[1] == 0 and bottom[1] <= 1):
                return False
            adj = scroll.get_vadjustment()
            page = adj.get_page_size()
            value = adj.get_value()
            upper = adj.get_upper()
            if bottom[1] > value + page:
                adj.set_value(min(bottom[1] - page + 8, max(0, upper - page)))
            elif top[1] < value:
                adj.set_value(max(0, top[1]))
            if focus is not None and focus.get_visible() and focus.get_sensitive():
                saved = adj.get_value()
                focus.grab_focus()
                if abs(adj.get_value() - saved) > 1:
                    adj.set_value(saved)
            return False

        alloc = widget.get_allocation()
        if widget.get_mapped() and alloc.height > 1 and alloc.y >= 0:
            self.GLib.idle_add(do_scroll, priority=self.GLib.PRIORITY_LOW)
            return

        hid = [None]
        def on_alloc(_w, a):
            if a.height > 1 and a.y >= 0:
                if hid[0] is not None:
                    widget.disconnect(hid[0])
                    hid[0] = None
                self.GLib.idle_add(do_scroll, priority=self.GLib.PRIORITY_LOW)
        hid[0] = widget.connect("size-allocate", on_alloc)

    def run_assistant(self, action, yes=False, delete_models=False):
        if self.busy:
            return
        args = ["assistant", action]
        if yes:
            args.append("--yes")
        if delete_models:
            args.append("--delete-models")
        self.busy = True
        self.active_app = "assistant"
        self.active_action = action
        self.auth_attempts = 0
        self.auth_cancelled = False
        self.auth_respond = None
        self.set_controls_sensitive(False)
        verbs = {
            "on": "Turning the local AI assistant on…",
            "install": "Installing the local AI assistant's settings helper…",
            "off": "Turning the local AI assistant off…",
            "uninstall": "Uninstalling the local AI assistant…",
        }
        self.win.set_status(verbs.get(action, "Updating the local AI assistant…"))

        env = dict(os.environ)
        wrapper = None
        server = None
        try:
            server = AskpassIpcServer(self.on_askpass_request)
            wrapper = create_askpass_wrapper(env, server.socket_path)
            env["SUDO_ASKPASS"] = wrapper
        except OSError:
            if server is not None:
                server.close()
                server = None
            cleanup_askpass_wrapper(wrapper)
            wrapper = None
            env.pop("SUDO_ASKPASS", None)
        self.askpass_server = server
        self.askpass_wrapper = wrapper

        def work():
            rc, err = 1, ""
            try:
                proc = subprocess.Popen(
                    [find_demiarch(), "apps", *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    env=env,
                )
                self.proc = proc
                try:
                    out, serr = proc.communicate(timeout=300)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, serr = proc.communicate()
                    err = "timed out"
                rc = proc.returncode if proc.returncode is not None else 1
                if not err:
                    err = last_line(subprocess.CompletedProcess([], rc, out, serr))
            except (OSError, subprocess.SubprocessError) as exc:
                err = str(exc)
            self.GLib.idle_add(self._assistant_done, action, rc, err)

        threading.Thread(target=work, daemon=True).start()

    def _assistant_done(self, action="", rc=0, err=""):
        respond = self.auth_respond
        self.auth_respond = None
        if respond is not None:
            respond(False)
        self.hide_inline_auth()
        if self.askpass_server is not None:
            self.askpass_server.close()
            self.askpass_server = None
        cleanup_askpass_wrapper(self.askpass_wrapper)
        self.askpass_wrapper = None
        self.proc = None
        cancelled = self.auth_cancelled
        self.busy = False
        self.active_app = None
        self.active_action = None
        if self.closed:
            return False
        self.reload()
        if cancelled or rc != 0:
            self.sync_assistant_switch(self.assistant_enabled)
        if cancelled:
            self.win.set_status("Authentication cancelled; the local AI assistant was not changed")
            return False
        if rc == 0:
            done = {
                "on": "Local AI assistant is on",
                "install": "Settings helper is installed. The local AI assistant can change settings.",
                "off": "Local AI assistant is off. Its model is kept.",
                "uninstall": err or "Local AI assistant uninstalled",
            }
            self.win.set_status(done.get(action, err or "Local AI assistant updated"))
        else:
            verb = {"on": "turn on", "off": "turn off", "uninstall": "uninstall",
                    "install": "install the settings helper for"}.get(action, "change")
            detail = f": {err}" if err else ""
            self.win.set_status(f"Could not {verb} the local AI assistant{detail}", error=True)
        return False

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
        sync_btn = None
        if state != "not-installed" and app.get("bundled_config"):
            sync_btn = Gtk.Button(label="Sync config")
            sync_btn.demiarch_row_id = "apps-sync"  # Settings window Advanced (#661)
            sync_btn.set_valign(Gtk.Align.CENTER)
            sync_btn.set_tooltip_text(
                "Replace this app's config with the one bundled in this release, "
                "after backing up the current one"
            )
            sync_btn.connect("clicked", self.on_sync, app_id)
            head.pack_end(sync_btn, False, False, 0)
            self.controls.append(sync_btn)
        card.pack_start(head, False, False, 0)

        # Progress and inline authentication sit between the header and the description,
        # so the card's bottom edge stays its description text and never puts buttons
        # against the next card's header control.
        progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        progress_box.set_no_show_all(True)
        progress_row = Gtk.Box(spacing=8)
        spinner = Gtk.Spinner()
        progress_row.pack_start(spinner, False, False, 0)
        progress_label = Gtk.Label(label="", xalign=0)
        progress_label.set_line_wrap(True)
        dg.style(progress_label, "demiarch-empty")
        progress_row.pack_start(progress_label, True, True, 0)
        progress_box.pack_start(progress_row, False, False, 0)
        progress = Gtk.ProgressBar()
        progress_box.pack_start(progress, False, False, 0)
        card.pack_start(progress_box, False, False, 0)

        auth_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        auth_box.set_no_show_all(True)
        auth_prompt = Gtk.Label(
            label="Enter your password to allow this change:", xalign=0
        )
        auth_prompt.set_line_wrap(True)
        auth_box.pack_start(auth_prompt, False, False, 0)
        auth_entry = Gtk.Entry()
        auth_entry.set_visibility(False)
        auth_entry.set_invisible_char("\u2022")
        auth_entry.set_placeholder_text("Password")
        auth_entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        auth_entry.connect("activate", self.on_auth_submit)
        auth_box.pack_start(auth_entry, False, False, 0)
        auth_error = Gtk.Label(label="", xalign=0)
        auth_error.set_line_wrap(True)
        auth_error.set_no_show_all(True)
        dg.style(auth_error, "demiarch-status")
        auth_error.get_style_context().add_class("error")
        auth_box.pack_start(auth_error, False, False, 0)
        auth_actions = Gtk.Box(spacing=8)
        auth_actions.set_halign(Gtk.Align.END)
        auth_cancel = Gtk.Button(label="Cancel")
        auth_cancel.connect("clicked", self.on_auth_cancel)
        auth_ok = Gtk.Button(label="Authenticate")
        dg.style(auth_ok, "suggested-action")
        auth_ok.connect("clicked", self.on_auth_submit)
        auth_actions.pack_start(auth_cancel, False, False, 0)
        auth_actions.pack_start(auth_ok, False, False, 0)
        auth_box.pack_start(auth_actions, False, False, 0)
        card.pack_start(auth_box, False, False, 0)

        # Confirmation before a config sync replaces anything, between the header and the
        # description, so the card's bottom edge stays its description text.
        confirm_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        confirm_box.set_no_show_all(True)
        confirm_label = Gtk.Label(label="", xalign=0)
        confirm_label.set_line_wrap(True)
        confirm_label.set_max_width_chars(64)
        confirm_box.pack_start(confirm_label, False, False, 0)
        confirm_actions = Gtk.Box(spacing=8)
        confirm_actions.set_halign(Gtk.Align.END)
        confirm_cancel = Gtk.Button(label="Cancel")
        confirm_cancel.connect("clicked", self.on_sync_cancel, app_id)
        confirm_replace = Gtk.Button(label="Back up and replace")
        dg.style(confirm_replace, "suggested-action")
        confirm_replace.connect("clicked", self.on_sync_confirm, app_id)
        confirm_actions.pack_start(confirm_cancel, False, False, 0)
        confirm_actions.pack_start(confirm_replace, False, False, 0)
        confirm_box.pack_start(confirm_actions, False, False, 0)
        card.pack_start(confirm_box, False, False, 0)

        desc = Gtk.Label(label=APP_DESCRIPTIONS.get(app_id, ""), xalign=0)
        desc.set_line_wrap(True)
        desc.set_max_width_chars(44)
        dg.style(desc, "demiarch-empty")
        card.pack_start(desc, False, False, 0)

        if app_id == "brave-origin" and state == "installed":
            spec = importlib.util.spec_from_file_location(
                "demiarch_newtab_settings", os.path.join(HERE, "newtab_settings.py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.build_row(self, card)

        self.rows[app_id] = {
            "state": state,
            "control": control,
            "badge": badge,
            "card": card,
            "progress_box": progress_box,
            "progress": progress,
            "progress_label": progress_label,
            "spinner": spinner,
            "auth_box": auth_box,
            "auth_entry": auth_entry,
            "auth_error": auth_error,
            "auth_prompt": auth_prompt,
            "sync": sync_btn,
            "confirm_box": confirm_box,
            "confirm_label": confirm_label,
            "confirm_pending": False,
        }
        return card

    def set_controls_sensitive(self, sensitive):
        # Disabling a focused control near the bottom would otherwise move focus to the top
        # and make the ScrolledWindow jump back to the start of the list.
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.list_box)):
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

    # ── bundled config sync ──────────────────────────────────────────────────────────
    def hide_sync_confirm(self, app_id):
        row = self.rows.get(app_id)
        if row is not None:
            row["confirm_pending"] = False
            row["confirm_box"].hide()
            row["confirm_box"].set_no_show_all(True)

    def on_sync(self, _btn, app_id):
        """Plan the sync first; ask in the card when it would replace the current config."""
        if self.busy or self.closed:
            return
        name = self.app_name(app_id)
        try:
            res = run_apps(["sync", app_id, "--dry-run"])
        except (OSError, subprocess.SubprocessError) as exc:
            self.win.set_status(f"Could not check the {name} config: {exc}", error=True)
            return
        plan = (res.stdout or "").strip()
        if res.returncode != 0:
            detail = last_line(res)
            self.win.set_status(
                f"Could not sync the {name} config" + (f": {detail}" if detail else ""), error=True
            )
            return
        if "would back up " not in plan:
            if "would copy " in plan:
                # No current config, so nothing is replaced and nothing needs confirming.
                self.start_change("sync", app_id)
            else:
                self.win.set_status(plan.splitlines()[-1] if plan else f"Nothing to sync for {name}")
            return
        row = self.rows.get(app_id)
        if row is None:
            return
        for other in self.rows:
            self.hide_sync_confirm(other)
        row["confirm_label"].set_text(
            f"Replace your {name} config with the one bundled in this release?\n"
            + "\n".join(line[0].upper() + line[1:] + "." for line in plan.splitlines())
            + "\nNothing changes until you choose Back up and replace."
        )
        row["confirm_pending"] = True
        row["confirm_box"].set_no_show_all(False)
        row["confirm_box"].show_all()
        self.scroll_widget_into_view(row["confirm_box"])
        self.win.set_status(f"Waiting for confirmation to sync the {name} config")

    def on_sync_cancel(self, _btn, app_id):
        self.hide_sync_confirm(app_id)
        self.win.set_status(f"Sync cancelled; the {self.app_name(app_id)} config was not changed")

    def on_sync_confirm(self, _btn, app_id):
        row = self.rows.get(app_id)
        if self.busy or row is None or not row.get("confirm_pending"):
            return
        self.hide_sync_confirm(app_id)
        self.start_change("sync", app_id)

    # ── progress ─────────────────────────────────────────────────────────────────────
    PROGRESS_TEXT = {
        "install": "Installing {name}…",
        "manage": "Taking over {name}…",
        "unmanage": "Releasing {name}…",
        "sync": "Syncing the {name} config…",
    }

    def app_name(self, app_id):
        return next(
            (a.get("name") for a in self.data.get("apps", []) if a.get("id") == app_id),
            app_id,
        )

    def show_progress(self, app_id, action):
        row = self.rows.get(app_id)
        if not row:
            return
        text = self.PROGRESS_TEXT[action].format(name=self.app_name(app_id))
        row["progress_label"].set_text(text)
        row["progress"].set_fraction(0.0)
        row["progress_box"].set_no_show_all(False)
        row["progress_box"].show_all()
        row["spinner"].start()
        if not self.pulse_source:
            self.pulse_source = self.GLib.timeout_add(120, self.pulse_progress)

    def pulse_progress(self):
        row = self.rows.get(self.active_app) if self.busy and not self.closed else None
        if not row:
            self.pulse_source = 0
            return False
        row["progress"].pulse()
        self.pulse_count += 1
        return True

    def stop_progress(self):
        if self.pulse_source:
            self.GLib.source_remove(self.pulse_source)
            self.pulse_source = 0
        for row in self.rows.values():
            spinner = row.get("spinner")
            if spinner is not None:
                spinner.stop()
            box = row.get("progress_box")
            if box is not None:
                box.hide()
                box.set_no_show_all(True)

    # ── inline authentication ────────────────────────────────────────────────────────
    def on_askpass_request(self, prompt, respond):
        """Called from the askpass server thread."""
        if self.closed:
            respond(False)
            return
        self.GLib.idle_add(self.show_inline_auth, prompt, respond)

    def show_inline_auth(self, prompt, respond):
        if self.closed or not self.busy:
            respond(False)
            return False
        # A newer request replaces an older prompt that was never answered.
        if self.auth_respond is not None and self.auth_respond is not respond:
            old = self.auth_respond
            self.auth_respond = None
            old(False)
        self.hide_inline_auth()
        app_id = self.active_app
        row = self.rows.get(app_id)
        if not row and app_id == "assistant":
            row = getattr(self, "assistant_auth", None)
        if not row:
            respond(False)
            return False
        self.auth_attempts += 1
        self.auth_respond = respond
        self.auth_app = app_id
        entry = row["auth_entry"]
        entry.set_text("")
        msg = (prompt or "").strip()
        row["auth_prompt"].set_text(
            msg if msg else "Enter your password to allow this change:"
        )
        if self.auth_attempts > 1:
            row["auth_error"].set_text("Incorrect password. Try again or press Cancel.")
            row["auth_error"].set_no_show_all(False)
            row["auth_error"].show()
        else:
            row["auth_error"].set_text("")
            row["auth_error"].hide()
            row["auth_error"].set_no_show_all(True)
        row["progress_label"].set_text("Waiting for your password…")
        row["auth_box"].set_no_show_all(False)
        row["auth_box"].show_all()
        if self.auth_attempts <= 1:
            row["auth_error"].hide()
        if self.auth_attempts > 1:
            self.win.set_status("Incorrect password. Try again or press Cancel.", error=True)
        elif app_id == "assistant":
            self.win.set_status("Password needed for the local AI assistant")
        else:
            self.win.set_status(f"Password needed for {self.app_name(app_id)}")
        self.scroll_widget_into_view(row["auth_box"], focus=entry)
        return False

    def hide_inline_auth(self):
        """Hide every inline prompt and clear its password entry."""
        rows = list(self.rows.values())
        if getattr(self, "assistant_auth", None):
            rows.append(self.assistant_auth)
        for row in rows:
            entry = row.get("auth_entry")
            if entry is not None:
                entry.set_text("")
            err = row.get("auth_error")
            if err is not None:
                err.set_text("")
                err.hide()
                err.set_no_show_all(True)
            box = row.get("auth_box")
            if box is not None:
                box.hide()
                box.set_no_show_all(True)
        self.auth_app = None

    def on_auth_submit(self, *_args):
        respond = self.auth_respond
        row = self.rows.get(self.auth_app)
        if row is None and self.auth_app == "assistant":
            row = getattr(self, "assistant_auth", None)
        if respond is None or row is None:
            return
        entry = row["auth_entry"]
        password = entry.get_text()
        entry.set_text("")
        if not password:
            row["auth_error"].set_text("Enter your password or press Cancel.")
            row["auth_error"].set_no_show_all(False)
            row["auth_error"].show()
            entry.grab_focus()
            return
        self.auth_respond = None
        app_id = self.auth_app
        self.hide_inline_auth()
        prow = self.rows.get(app_id)
        if prow and self.active_action:
            prow["progress_label"].set_text(
                self.PROGRESS_TEXT[self.active_action].format(name=self.app_name(app_id))
            )
        self.win.set_status("Checking password…")
        respond(True, password)
        password = ""

    def on_auth_cancel(self, *_args):
        respond = self.auth_respond
        if respond is None:
            return
        app_id = self.auth_app or self.active_app
        self.auth_respond = None
        self.auth_cancelled = True
        self.hide_inline_auth()
        if app_id == "assistant":
            self.sync_assistant_switch(self.assistant_enabled)
            self.win.set_status("Authentication cancelled; the local AI assistant was not changed")
        elif app_id:
            self.win.set_status(f"Authentication cancelled; {self.app_name(app_id)} was not changed")
        else:
            self.win.set_status("Authentication cancelled")
        respond(False)

    def on_destroy(self, *_args):
        self.closed = True
        self.stop_progress()
        respond = self.auth_respond
        self.auth_respond = None
        self.hide_inline_auth()
        if respond is not None:
            respond(False)
        if self.askpass_server is not None:
            self.askpass_server.close()
            self.askpass_server = None
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        cleanup_askpass_wrapper(self.askpass_wrapper)
        self.askpass_wrapper = None

    def start_change(self, action, app_id):
        if self.busy or self.closed:
            return
        self.busy = True
        self.active_app = app_id
        self.active_action = action
        self.auth_attempts = 0
        self.auth_cancelled = False
        self.auth_respond = None
        self.set_controls_sensitive(False)
        row = self.rows.get(app_id)
        if row is not None:
            row["control"].set_sensitive(False)
        name = self.app_name(app_id)
        verbs = {
            "install": "Installing",
            "manage": "Taking over",
            "unmanage": "Releasing",
            "sync": "Syncing the config of",
        }
        self.win.set_status(f"{verbs[action]} {name}…")
        self.show_progress(app_id, action)

        env = dict(os.environ)
        wrapper = None
        server = None
        try:
            server = AskpassIpcServer(self.on_askpass_request)
            wrapper = create_askpass_wrapper(env, server.socket_path)
            env["SUDO_ASKPASS"] = wrapper
        except OSError:
            if server is not None:
                server.close()
                server = None
            cleanup_askpass_wrapper(wrapper)
            wrapper = None
            env.pop("SUDO_ASKPASS", None)
        self.askpass_server = server
        self.askpass_wrapper = wrapper

        def worker():
            rc, err = 1, ""
            try:
                proc = subprocess.Popen(
                    [find_demiarch(), "apps", action, app_id, *(["--yes"] if action == "sync" else [])],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    env=env,
                )
                self.proc = proc
                try:
                    out, serr = proc.communicate(timeout=3600)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, serr = proc.communicate()
                    err = "timed out"
                rc = proc.returncode if proc.returncode is not None else 1
                if not err and action == "sync" and rc == 0:
                    # The result, with the backup location, is printed on stdout.
                    lines = (out or "").strip().splitlines()
                    err = lines[-1] if lines else ""
                elif not err:
                    err = last_line(subprocess.CompletedProcess([], rc, out, serr))
            except (OSError, subprocess.SubprocessError) as exc:
                err = str(exc)
            self.GLib.idle_add(self.finish_change, action, app_id, name, rc, err)

        threading.Thread(target=worker, daemon=True).start()

    def finish_change(self, action, app_id, name, rc, err):
        respond = self.auth_respond
        self.auth_respond = None
        if respond is not None:
            respond(False)
        self.stop_progress()
        self.hide_inline_auth()
        if self.askpass_server is not None:
            self.askpass_server.close()
            self.askpass_server = None
        cleanup_askpass_wrapper(self.askpass_wrapper)
        self.askpass_wrapper = None
        self.proc = None
        cancelled = self.auth_cancelled
        self.busy = False
        self.active_app = None
        self.active_action = None
        if self.closed:
            return False
        self.reload()
        if cancelled:
            self.win.set_status(f"Authentication cancelled; {name} was not changed")
            return False
        state = (self.rows.get(app_id) or {}).get("state")
        if action == "sync":
            if rc == 0:
                self.win.set_status(err or f"Synced the {name} config")
            else:
                self.win.set_status(
                    f"Could not sync the {name} config" + (f": {err}" if err else ""), error=True
                )
            return False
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
    focus_assistant = False
    if "--focus" in argv[1:]:
        idx = argv.index("--focus")
        if argv[idx + 1:] != ["assistant"]:
            print("apps-settings.py: usage: apps-settings.py --focus assistant", file=sys.stderr)
            return 2
        focus_assistant = True
    if "--dump" in argv[1:]:
        print(json.dumps(read_status(), indent=2))
        return 0
    if "--askpass-ipc" in argv[1:]:
        idx = argv.index("--askpass-ipc")
        prompt = argv[idx + 1] if len(argv) > idx + 1 else ""
        return run_askpass_ipc(os.environ.get("DEMIARCH_APPS_ASKPASS_SOCKET", ""), prompt)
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
    if focus_assistant:
        app.scroll_widget_into_view(app.assistant_entry, focus=app.assistant_switch)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
