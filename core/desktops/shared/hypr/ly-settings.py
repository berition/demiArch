#!/usr/bin/env python3
"""Login screen settings for ly (demiArch #140).

Inspect and change the ly login screen: the background preset (the default is a calm,
solid dA purple), the animation, the colors, the field focused first, the clocks, and the
borders, key hints, box background and Num Lock. Every change goes through this file, so
the window and the command line behave the same.

  ly-settings.py                      the settings window
  ly-settings.py --dump               the current settings as JSON (no display needed)
  ly-settings.py status               every setting, one "key = value" line each
  ly-settings.py get KEY              one value
  ly-settings.py set KEY VALUE        change one setting
  ly-settings.py preset NAME          apply a preset (purple-gradient, solid-purple, colormix, none)
  ly-settings.py presets              the preset names
  ly-settings.py apply KEY=VALUE ...  change several settings in one save
  ly-settings.py reset                back to the demiArch defaults
  ly-settings.py keys                 the settings that can be changed
  ly-settings.py preview --png OUT    save the login screen as a PNG image

Preview options:
  --frame N         advance the animation N frames first (default: 0)
  --config PATH     render this ly config instead of the current one
  --size WxH        image size in pixels (default: 1920x1072)
  --cells COLSxROWS console grid (default: 240x67)
  --highlight REGION   highlight box, border, hints, background, animation or clock

Options: --config PATH   the ly config to use (default: $LY_CONFIG, else /etc/ly/config.ini)

Only real ly 1.4.1 config.ini keys are accepted, and values are checked the way ly reads
them. Comments and other lines stay as they are. The changed settings are also recorded in
PATH.demiarch-overrides, which "demiarch converge" applies again after it writes the default
config, so an update does not undo them.

/etc/ly/config.ini belongs to root. When it is not writable, the command line says to run it
with sudo (exit 3). Changes in the window stay pending until Apply. The Apply button then
becomes an inline password prompt, and sudo -A saves all changes together; the password
goes to sudo over its private askpass connection only.
"""
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile

DEFAULT_CONFIG = "/etc/ly/config.ini"
OVERRIDES_SUFFIX = ".demiarch-overrides"
HERE = os.path.dirname(os.path.realpath(__file__))
DEFAULTS_FILE = os.path.normpath(os.path.join(HERE, "..", "..", "..", "packages", "ly", "config.ini"))
EXIT_NEEDS_ROOT = 3

ANIMATIONS = ("none", "doom", "matrix", "colormix", "gameoflife", "dur_file")
INPUTS = ("info_line", "session", "login", "password")
BIGCLOCKS = ("none", "en", "fa")
BOOLS = ("true", "false")

# key: (kind, extra)
KEYS = {
    "animation": ("enum", ANIMATIONS),
    "animation_frame_delay": ("int", (0, 65535)),
    "animation_timeout_sec": ("int", (0, 4095)),
    "bg": ("color", None),
    "fg": ("color", None),
    "border_fg": ("color", None),
    "error_bg": ("color", None),
    "error_fg": ("color", None),
    "colormix_col1": ("color", None),
    "colormix_col2": ("color", None),
    "colormix_col3": ("color", None),
    "default_input": ("enum", INPUTS),
    "clock": ("text", None),
    "bigclock": ("enum", BIGCLOCKS),
    "bigclock_12hr": ("bool", None),
    "bigclock_seconds": ("bool", None),
    "hide_borders": ("bool", None),
    "hide_key_hints": ("bool", None),
    "blank_box": ("bool", None),
    "numlock": ("bool", None),
}
ORDER = list(KEYS)

# ly's own defaults, for a key missing from both the config and the demiArch defaults.
LY_DEFAULTS = {
    "animation": "none",
    "animation_frame_delay": "5",
    "animation_timeout_sec": "0",
    "bg": "0x00000000",
    "fg": "0x00FFFFFF",
    "border_fg": "0x00FFFFFF",
    "error_bg": "0x00000000",
    "error_fg": "0x01FF0000",
    "colormix_col1": "0x00FF0000",
    "colormix_col2": "0x000000FF",
    "colormix_col3": "0x20000000",
    "default_input": "login",
    "clock": "null",
    "bigclock": "none",
    "bigclock_12hr": "false",
    "bigclock_seconds": "false",
    "hide_borders": "false",
    "hide_key_hints": "false",
    "blank_box": "true",
    "numlock": "true",
}

# The soft dA purple gradient: ly 1.4.1 has no static gradient, so colormix with three close
# purple tones and a slow frame delay.
PRESETS = {
    "purple-gradient": {
        "animation": "colormix",
        "animation_frame_delay": "60",
        "animation_timeout_sec": "0",
        "bg": "0x002a1d55",
        "error_bg": "0x002a1d55",
        "colormix_col1": "0x002a1d55",
        "colormix_col2": "0x003a2380",
        "colormix_col3": "0x00523886",
    },
    "solid-purple": {
        "animation": "none",
        "bg": "0x002a1d55",
        "error_bg": "0x002a1d55",
    },
    "colormix": {
        "animation": "colormix",
        "animation_frame_delay": "5",
        "animation_timeout_sec": "0",
        "bg": "0x00141218",
        "error_bg": "0x00141218",
        "colormix_col1": "0x00141218",
        "colormix_col2": "0x003a2380",
        "colormix_col3": "0x00764a9e",
    },
    "none": {
        "animation": "none",
    },
}
PRESET_ORDER = ("purple-gradient", "solid-purple", "colormix", "none")


class SettingsError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def config_path(explicit=None):
    return explicit or os.environ.get("LY_CONFIG") or DEFAULT_CONFIG


def overrides_path(path):
    return path + OVERRIDES_SUFFIX


LINE_RE = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)(.*?)(\s*)$")


def read_lines(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as fh:
        return fh.read().splitlines(keepends=True)


def parse_values(lines):
    values = {}
    for line in lines:
        m = LINE_RE.match(line.rstrip("\n"))
        if m and not line.lstrip().startswith("#"):
            values[m.group(2)] = m.group(4)
    return values


def check_not_symlink(path, what):
    if os.path.islink(path):
        raise SettingsError(f"refusing to use a symlink as the {what}: {path}")


def load_defaults():
    values = dict(LY_DEFAULTS)
    if os.path.isfile(DEFAULTS_FILE):
        values.update({k: v for k, v in parse_values(read_lines(DEFAULTS_FILE)).items() if k in KEYS})
    return values


def current_settings(path):
    if not os.path.isfile(path):
        raise SettingsError(f"there is no ly config at {path}")
    values = parse_values(read_lines(path))
    defaults = load_defaults()
    return {k: values.get(k, defaults[k]) for k in ORDER}


# ------------------------------------------------------------------------------- validation ──
COLOR_RE = re.compile(r"^0[xX][0-9a-fA-F]{1,8}$")


def validate(key, value):
    if key not in KEYS:
        raise SettingsError(f"unknown setting: {key} (see: ly-settings.sh keys)")
    kind, extra = KEYS[key]
    value = value.strip()
    if kind == "enum":
        if value not in extra:
            raise SettingsError(f"{key} must be one of: {', '.join(extra)}")
        return value
    if kind == "bool":
        low = value.lower()
        if low in ("true", "1", "yes", "on"):
            return "true"
        if low in ("false", "0", "no", "off"):
            return "false"
        raise SettingsError(f"{key} must be true or false")
    if kind == "int":
        if not re.fullmatch(r"[0-9]+", value):
            raise SettingsError(f"{key} must be a whole number from {extra[0]} to {extra[1]}")
        n = int(value)
        if not extra[0] <= n <= extra[1]:
            raise SettingsError(f"{key} must be a whole number from {extra[0]} to {extra[1]}")
        return str(n)
    if kind == "color":
        if COLOR_RE.fullmatch(value):
            return "0x" + value[2:].lower().rjust(8, "0")
        if re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            return "0x00" + value[1:].lower()
        raise SettingsError(f"{key} must be a ly color in 0xSSRRGGBB format, e.g. 0x003a2380")
    if kind == "text":
        if value == "":
            return "null"
        if any(ord(c) < 32 for c in value) or "\n" in value:
            raise SettingsError(f"{key} cannot contain control characters")
        # ly treats # as the start of a comment.
        if "#" in value.replace("\\#", ""):
            raise SettingsError(f"{key}: write \\# for a # character")
        return value
    raise SettingsError(f"unknown setting: {key}")


# ------------------------------------------------------------------------------------ files ──
def apply_values(lines, changes, append=True):
    """Lines with each changed key replaced in place, or added at the end if missing."""
    out = list(lines)
    newline = "\n"
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    remaining = dict(changes)
    for i, line in enumerate(out):
        if line.lstrip().startswith("#"):
            continue
        m = LINE_RE.match(line.rstrip("\n"))
        if m and m.group(2) in remaining:
            key = m.group(2)
            out[i] = f"{m.group(1)}{key}{m.group(3)}{remaining.pop(key)}\n"
    for key, value in (remaining.items() if append else []):
        out.append(f"{key} = {value}{newline}")
    return out


def atomic_write(path, lines, mode=0o644):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".ly-settings-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.writelines(lines)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_overrides(path):
    ovr = overrides_path(path)
    if os.path.islink(ovr):
        raise SettingsError(f"refusing to use a symlink as the saved settings: {ovr}")
    if not os.path.isfile(ovr):
        return {}
    return {k: v for k, v in parse_values(read_lines(ovr)).items() if k in KEYS}


def writable(path):
    directory = os.path.dirname(os.path.abspath(path))
    if os.path.exists(path):
        return os.access(path, os.W_OK) and os.access(directory, os.W_OK)
    return os.access(directory, os.W_OK)


def ensure_writable(path):
    ovr = overrides_path(path)
    if os.geteuid() != 0 and not (writable(path) and writable(ovr)):
        raise SettingsError(
            f"{path} is not writable; run this command with sudo, e.g. sudo ~/.config/hypr/ly-settings.sh ...",
            EXIT_NEEDS_ROOT,
        )


def save(path, changes=None, reset=False):
    check_not_symlink(path, "ly config")
    if not os.path.isfile(path):
        raise SettingsError(f"there is no ly config at {path}")
    overrides = {} if reset else read_overrides(path)
    ensure_writable(path)
    lines = read_lines(path)
    if reset:
        defaults = load_defaults()
        # Keys missing from the file keep ly's own default, so reset does not add them.
        lines = apply_values(lines, {k: defaults[k] for k in ORDER}, append=False)
        if changes:
            lines = apply_values(lines, changes)
        # Write the defaults first, so a failed write keeps the saved settings.
        atomic_write(path, lines)
        ovr = overrides_path(path)
        if changes:
            write_override_values(path, changes)
        elif os.path.lexists(ovr):
            os.unlink(ovr)
        return
    lines = apply_values(lines, changes)
    overrides.update(changes)
    atomic_write(path, lines)
    write_override_values(path, overrides)


def write_override_values(path, overrides):
    header = [
        "# Written by demiArch Login Screen settings (ly-settings.sh).\n",
        "# demiarch converge applies these to /etc/ly/config.ini after writing the defaults.\n",
    ]
    atomic_write(overrides_path(path), header + [f"{k} = {overrides[k]}\n" for k in ORDER if k in overrides])


# -------------------------------------------------------------------------------------- CLI ──
def usage(code=1):
    print(__doc__.strip().split("\n\nOnly real")[0].split("\n", 1)[1].strip(), file=sys.stderr if code else sys.stdout)
    return code


def cli(argv, path):
    if not argv:
        return usage()
    cmd, args = argv[0], argv[1:]
    if cmd in ("-h", "--help", "help"):
        return usage(0)
    if cmd == "keys":
        for k in ORDER:
            kind, extra = KEYS[k]
            if kind == "enum":
                detail = ", ".join(extra)
            elif kind == "int":
                detail = f"{extra[0]}..{extra[1]}"
            elif kind == "color":
                detail = "0xSSRRGGBB"
            elif kind == "bool":
                detail = "true, false"
            else:
                detail = "text, or null"
            print(f"{k}\t{detail}")
        return 0
    if cmd == "preview":
        return preview_cli(args, path)
    if cmd == "presets":
        print("\n".join(PRESET_ORDER))
        return 0
    if cmd in ("status", "show"):
        for k, v in current_settings(path).items():
            print(f"{k} = {v}")
        return 0
    if cmd == "get":
        if len(args) != 1:
            raise SettingsError("usage: get KEY")
        if args[0] not in KEYS:
            raise SettingsError(f"unknown setting: {args[0]} (see: ly-settings.sh keys)")
        print(current_settings(path)[args[0]])
        return 0
    if cmd == "set":
        if len(args) != 2:
            raise SettingsError("usage: set KEY VALUE")
        value = validate(args[0], args[1])
        save(path, {args[0]: value})
        print(f"{args[0]} = {value}")
        return 0
    if cmd == "preset":
        if len(args) != 1 or args[0] not in PRESETS:
            raise SettingsError(f"usage: preset NAME ({', '.join(PRESET_ORDER)})")
        save(path, dict(PRESETS[args[0]]))
        print(f"preset = {args[0]}")
        return 0
    if cmd == "apply":
        items = list(args)
        reset = bool(items and items[0] == "--reset")
        if reset:
            items = items[1:]
        if not items and not reset:
            raise SettingsError("usage: apply [--reset] KEY=VALUE [KEY=VALUE ...]")
        changes = {}
        for item in items:
            key, sep, value = item.partition("=")
            if not sep:
                raise SettingsError("usage: apply [--reset] KEY=VALUE [KEY=VALUE ...]")
            changes[key] = validate(key, value)
        save(path, changes, reset=reset)
        print("applied = " + (", ".join(k for k in ORDER if k in changes) or "demiArch defaults"))
        return 0
    if cmd == "reset":
        save(path, reset=True)
        print("reset = demiArch defaults")
        return 0
    raise SettingsError(f"unknown command: {cmd}")


PREVIEW_USAGE = ("usage: preview --png OUT [--frame N] [--config PATH] [--size WxH] "
                 "[--cells COLSxROWS] [--highlight REGION]")


def preview_cli(args, path):
    opts = {}
    allowed = ("--png", "--frame", "--config", "--size", "--cells", "--highlight")
    if args in (["-h"], ["--help"]):
        print(PREVIEW_USAGE)
        return 0
    i = 0
    while i < len(args):
        name, eq, value = args[i].partition("=")
        if name not in allowed:
            raise SettingsError(f"unknown preview option: {args[i]}\n{PREVIEW_USAGE}")
        if not eq:
            if i + 1 >= len(args):
                raise SettingsError(f"{name} needs a value\n{PREVIEW_USAGE}")
            value = args[i + 1]
            i += 1
        opts[name] = value
        i += 1
    out = opts.get("--png")
    if not out:
        raise SettingsError(PREVIEW_USAGE)
    frame_text = opts.get("--frame", "0")
    if not re.fullmatch(r"[0-9]{1,5}", frame_text) or int(frame_text) > 10000:
        raise SettingsError("--frame must be a whole number from 0 to 10000")
    frame = int(frame_text)
    path = config_path(opts.get("--config") or path)
    settings = current_settings(path)
    for k, v in settings.items():
        # Keep the original clock text, including escaped # characters.
        checked = validate(k, v)
        if k != "clock":
            settings[k] = checked

    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import ly_preview
    except ImportError as err:
        raise SettingsError(f"the preview needs {err.name or err}; install python-cairo "
                            "and ly_preview.py beside ly-settings.py") from err

    # Title and other ly options that this settings window does not edit.
    extra = dict(ly_preview.DEFAULTS)
    if os.path.isfile(DEFAULTS_FILE):
        extra.update(parse_values(read_lines(DEFAULTS_FILE)))
    extra.update(parse_values(read_lines(path)))
    merged = {k: v for k, v in extra.items() if k in ly_preview.DEFAULTS}
    merged.update(settings)

    highlight = opts.get("--highlight")
    if highlight is not None and highlight not in ly_preview.REGIONS:
        raise SettingsError("--highlight must be one of: " + ", ".join(ly_preview.REGIONS))
    size = (None, None)
    if "--size" in opts:
        m = re.fullmatch(r"([0-9]{1,5})[xX]([0-9]{1,5})", opts["--size"])
        if not m or not all(1 <= int(n) <= 8192 for n in m.groups()):
            raise SettingsError("--size must be WxH in pixels, each from 1 to 8192, e.g. 1000x600")
        size = tuple(int(n) for n in m.groups())

    cells = (ly_preview.DEFAULT_COLS, ly_preview.DEFAULT_ROWS)
    if "--cells" in opts:
        m = re.fullmatch(r"([0-9]{1,4})[xX]([0-9]{1,4})", opts["--cells"])
        if not m or int(m.group(1)) < ly_preview.MIN_COLS or int(m.group(2)) < ly_preview.MIN_ROWS \
                or int(m.group(1)) > 1000 or int(m.group(2)) > 1000:
            raise SettingsError(f"--cells must be COLSxROWS, at least {ly_preview.MIN_COLS}x"
                                f"{ly_preview.MIN_ROWS} and at most 1000x1000, e.g. 240x67")
        cells = tuple(int(n) for n in m.groups())

    if os.path.realpath(out) in (os.path.realpath(path), os.path.realpath(overrides_path(path))):
        raise SettingsError("the PNG output must not overwrite the ly config")

    tmp = None
    try:
        preview = ly_preview.LyPreview(merged, cols=cells[0], rows=cells[1])
        for _ in range(frame):
            preview.step()
        directory = os.path.dirname(os.path.abspath(out))
        fd, tmp = tempfile.mkstemp(prefix=".ly-preview-", suffix=".png", dir=directory)
        os.close(fd)
        width, height = preview.save_png(tmp, size[0], size[1], highlight)
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, out)
        tmp = None
    except (ValueError, OSError, IndexError, OverflowError, ZeroDivisionError) as err:
        raise SettingsError(f"could not write the preview: {err}") from err
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    print(f"wrote {out} ({width}x{height}, frame {frame})")
    return 0


def matching_preset(settings):
    for name in PRESET_ORDER:
        if all(settings.get(k) == v for k, v in PRESETS[name].items()):
            return name
    return ""


# -------------------------------------------------------------------------------------- GUI ──
def ly_color_to_hex(value):
    """#rrggbb for a ly 0xSSRRGGBB color, or None for the terminal default."""
    try:
        n = int(value, 0)
    except ValueError:
        return None
    if n == 0:
        return None
    return "#%06x" % (n & 0xFFFFFF)


import socket
import threading


def create_askpass_wrapper(ipc_socket):
    """A private 0700 SUDO_ASKPASS wrapper that asks this window for the password over the
    private Unix socket ipc_socket (ly-settings.py --askpass-ipc).

    The socket path is not a secret. The password itself never goes into the wrapper.
    """
    tmp_dir = tempfile.mkdtemp(prefix="demiarch-ly-askpass-")
    os.chmod(tmp_dir, 0o700)
    wrapper = os.path.join(tmp_dir, "askpass.sh")
    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        f"export DEMIARCH_LY_ASKPASS_SOCKET={shlex.quote(ipc_socket or '')}",
        f"exec {shlex.quote(sys.executable or 'python3')} "
        f"{shlex.quote(os.path.realpath(__file__))} --askpass-ipc \"$@\"",
    ]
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
        if parent and os.path.basename(parent).startswith("demiarch-ly-askpass-"):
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
        self.tmp_dir = tempfile.mkdtemp(prefix="demiarch-ly-askpass-")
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
    """SUDO_ASKPASS helper: ask the Login Screen window and print the password for sudo."""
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



def same_value(key, a, b):
    if a == b:
        return True
    try:
        return validate(key, a or "") == validate(key, b or "")
    except SettingsError:
        return False


class PendingSettings:
    """The saved login screen settings and the window's unsaved edits."""

    def __init__(self):
        self.load({})

    def load(self, values):
        self.saved = dict(values)
        self.pending = dict(values)
        self.invalid = {}
        self.resetting = False

    @property
    def changes(self):
        return {
            k: self.pending[k]
            for k in ORDER
            if k in self.pending and not same_value(k, self.saved.get(k), self.pending[k])
        }

    @property
    def dirty(self):
        return bool(self.resetting or self.invalid or self.changes)

    def set(self, key, value):
        try:
            normalized = validate(key, value)
        except SettingsError as err:
            self.invalid[key] = str(err)
            return False
        self.invalid.pop(key, None)
        if not self.resetting and same_value(key, self.saved.get(key), normalized):
            self.pending[key] = self.saved[key]
        else:
            self.pending[key] = normalized
        return True

    def reset(self, has_overrides=False):
        self.pending = load_defaults()
        self.invalid = {}
        self.resetting = bool(has_overrides or self.changes)

    def command_args(self):
        if self.invalid:
            raise SettingsError(next(iter(self.invalid.values())))
        if self.resetting:
            defaults = load_defaults()
            extra = [
                f"{k}={self.pending[k]}"
                for k in ORDER
                if not same_value(k, defaults[k], self.pending[k])
            ]
            return ["apply", "--reset", *extra]
        return ["apply", *[f"{k}={v}" for k, v in self.changes.items()]]


class LoginScreenSettings:
    COLOR_KEYS = ("bg", "fg", "border_fg", "error_bg", "error_fg",
                  "colormix_col1", "colormix_col2", "colormix_col3")

    def __init__(self, dg, Gtk, Gdk, GLib, path, host=None):
        self.dg, self.Gtk, self.Gdk, self.GLib = dg, Gtk, Gdk, GLib
        self.path = path
        self.loading = True
        self.busy = False
        self.closed = False
        self.proc = None
        self.askpass_server = None
        self.askpass_wrapper = None
        self.auth_respond = None
        self.auth_attempts = 0
        self.auth_cancelled = False
        self._pending_password = None
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow("Login Screen", 760, 760,
                                     subtitle="The ly login screen: background, colors and layout")
        self.reset_button = self.win.add_header_button("Reset to demiArch defaults", self.on_reset)
        self.win.connect("destroy", self.on_destroy)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)

        # The Apply button itself becomes the password prompt, then shows the result (#749).
        self.model = PendingSettings()
        self.flow = "idle"
        self.apply_running = False
        self.apply_message = ""
        self.auth_rejected = False
        self.discard_after_cancel = False
        self.actions = Gtk.Box(spacing=8)
        dg.style(self.actions, "demiarch-card")
        self.actions.set_valign(Gtk.Align.FILL)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        left.set_valign(Gtk.Align.CENTER)
        self.apply_status = Gtk.Label(label="No unapplied changes", xalign=0)
        self.apply_status.set_line_wrap(True)
        self.apply_status.set_max_width_chars(40)
        left.pack_start(self.apply_status, False, False, 0)
        self.actions.pack_start(left, True, True, 0)

        self.discard_button = Gtk.Button(label="Discard")
        self.discard_button.set_tooltip_text("Discard unapplied changes and restore the saved settings")
        self.discard_button.connect("clicked", self.on_discard)
        self.actions.pack_start(self.discard_button, False, False, 0)

        self.apply_button = Gtk.Button(label="Apply")
        dg.style(self.apply_button, "suggested-action")
        self.apply_button.connect("clicked", self.on_apply)
        self.actions.pack_start(self.apply_button, False, False, 0)

        self.auth = Gtk.Box(spacing=8)
        self.auth_label = Gtk.Label(label="Password", xalign=0)
        self.auth.pack_start(self.auth_label, False, False, 0)
        self.auth_entry = Gtk.Entry()
        self.auth_entry.set_visibility(False)
        self.auth_entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.auth_entry.set_placeholder_text("Your password")
        self.auth_entry.set_width_chars(12)
        self.auth_entry.connect("activate", self.on_auth_submit)
        self.auth.pack_start(self.auth_entry, True, True, 0)
        self.auth_confirm = Gtk.Button(label="Confirm")
        dg.style(self.auth_confirm, "suggested-action")
        self.auth_confirm.connect("clicked", self.on_auth_submit)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", self.on_auth_cancel)
        self.auth.pack_start(self.auth_confirm, False, False, 0)
        self.auth.pack_start(cancel, False, False, 0)
        self.actions.pack_start(self.auth, False, False, 0)

        self.applying_box = Gtk.Box(spacing=8)
        self.applying_spinner = Gtk.Spinner()
        self.applying_box.pack_start(self.applying_spinner, False, False, 0)
        self.applying_box.pack_start(Gtk.Label(label="Applying…"), False, False, 0)
        self.actions.pack_start(self.applying_box, False, False, 0)

        for widget in (self.discard_button, self.apply_button, self.auth, self.applying_box):
            for child in (widget.get_children() if isinstance(widget, Gtk.Container) else []):
                child.show_all()
            widget.set_no_show_all(True)

        # Keep these controls outside the scrolled list so the password prompt does not
        # scroll the settings (#549).
        self.settings_scroll = scroll
        self.win.content.pack_start(scroll, True, True, 0)
        self.win.content.pack_end(self.actions, False, False, 0)

        # Live preview of the login screen (#688), above the settings list.
        self.preview = None
        self.preview_note = None
        self.preview_rows = []
        self.preview_valid = {}
        self._resize_idle = None
        self._pending_preview_height = None
        self._hierarchy_handler = None
        preview_err = None
        try:
            if HERE not in sys.path:
                sys.path.insert(0, HERE)
            import ly_preview
            self.preview = ly_preview.LyPreviewWidget(self.preview_settings())
        except (ImportError, ValueError) as err:
            self.preview = None
            preview_err = err
        if self.preview is not None:
            frame = Gtk.Frame()
            frame.set_shadow_type(Gtk.ShadowType.NONE)
            self.preview.set_size_request(320, 300)
            frame.add(self.preview)
            frame.connect("size-allocate", self.resize_preview)
            self.win.content.pack_start(frame, False, False, 0)
            self.win.content.reorder_child(frame, 0)
            self.preview_scroll = scroll
            self.preview_pointer_window = None
            self.preview_pointer_handlers = []
            self._hierarchy_handler = self.win.connect("hierarchy-changed", self.attach_preview_pointer)
            self.attach_preview_pointer()
        elif preview_err is not None:
            missing_cairo = (
                isinstance(preview_err, ImportError)
                and (getattr(preview_err, "name", None) == "cairo"
                     or "cairo" in str(preview_err).lower())
            )
            note_text = (
                "Live preview unavailable: install python-cairo to see the login screen preview."
                if missing_cairo
                else f"Live preview unavailable ({preview_err})."
            )
            note = Gtk.Label(label=note_text, xalign=0)
            note.set_line_wrap(True)
            dg.style(note, "demiarch-empty")
            self.preview_note = note
            self.win.content.pack_start(note, False, False, 0)
            self.win.content.reorder_child(note, 0)

        # Presets
        card = self.card(box)
        card.pack_start(Gtk.Label(label="Background preset", xalign=0), False, False, 0)
        hint = Gtk.Label(
            label="The default is a calm, solid dA purple with no animation. The soft gradient "
                  "uses ly's color mixing animation with close purple tones and slow frames.",
            xalign=0)
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        card.pack_start(hint, False, False, 0)
        row = Gtk.FlowBox()
        row.set_selection_mode(Gtk.SelectionMode.NONE)
        row.set_homogeneous(False)
        row.set_column_spacing(8)
        row.set_row_spacing(6)
        row.set_min_children_per_line(1)
        row.set_max_children_per_line(4)
        self.preset_buttons = {}
        labels = {"purple-gradient": "Soft dA purple gradient", "solid-purple": "Solid dA purple",
                  "colormix": "Classic colormix", "none": "No animation"}
        for name in PRESET_ORDER:
            b = Gtk.Button(label=labels[name])
            b.connect("clicked", self.on_preset, name)
            item = Gtk.FlowBoxChild()
            item.set_can_focus(False)
            item.add(b)
            row.add(item)
            self.preset_buttons[name] = b
        card.pack_start(row, False, False, 0)
        self.preset_label = Gtk.Label(label="", xalign=0)
        dg.style(self.preset_label, "demiarch-empty")
        card.pack_start(self.preset_label, False, False, 0)
        self.watch_row(card, "animation")

        # Animation
        card = self.card(box)
        self.animation = self.combo_row(card, "Animation", ANIMATIONS, "animation")
        self.frame_delay = self.spin_row(card, "Frame delay (ms)", 0, 65535, "animation_frame_delay")
        self.timeout = self.spin_row(card, "Stop animation after (seconds, 0 = never)", 0, 4095,
                                     "animation_timeout_sec")

        # Colors
        card = self.card(box)
        card.pack_start(Gtk.Label(label="Colors", xalign=0), False, False, 0)
        self.colors = {}
        names = {"bg": "Background", "fg": "Text", "border_fg": "Border", "error_bg": "Error background",
                 "error_fg": "Error text", "colormix_col1": "Gradient color 1",
                 "colormix_col2": "Gradient color 2", "colormix_col3": "Gradient color 3"}
        for key in self.COLOR_KEYS:
            entry = Gtk.Entry()
            entry.set_width_chars(12)
            entry.connect("activate", self.on_color_entry, key)
            button = Gtk.ColorButton()
            button.connect("color-set", self.on_color_button, key)
            color = Gtk.Box(spacing=8)
            color.pack_start(entry, False, False, 0)
            color.pack_start(button, False, False, 0)
            self.setting_row(card, names[key], key, color, advanced=True)
            self.colors[key] = (entry, button)
            entry.connect("changed", self.on_preview_entry, key)

        # Layout: choices first, then the switches together in one card.
        card = self.card(box)
        self.default_input = self.combo_row(card, "Focus first", INPUTS, "default_input")
        self.bigclock = self.combo_row(card, "Big clock", BIGCLOCKS, "bigclock")
        self.clock = Gtk.Entry()
        self.clock.connect("activate", self.on_clock)
        self.clock.connect("changed", self.on_preview_entry, "clock")
        self.setting_row(card, "Clock format (strftime, null hides it)", "clock", self.clock,
                         advanced=True)

        card = self.card(box)
        self.switches = {}
        for key, title, sub in (
            ("bigclock_12hr", "Big clock in 12-hour format", "Off uses 24-hour format"),
            ("bigclock_seconds", "Big clock shows seconds", ""),
            ("hide_borders", "Hide the box borders", ""),
            ("hide_key_hints", "Hide the key hints", "The power keys shown at the bottom"),
            ("blank_box", "Solid box background", "Off makes the login box transparent"),
            ("numlock", "Start with Num Lock on", "Turn on Num Lock for the login screen"),
        ):
            self.switches[key] = self.switch_row(card, title, sub, key)

        self.reload()

    def card(self, parent):
        card = self.dg.SettingsCard(spacing=6)
        self.dg.style(card, "demiarch-card")
        parent.pack_start(card, False, False, 0)
        return card

    def setting_row(self, card, title, key, control, subtitle="", advanced=False):
        if not hasattr(self, "setting_rows"):
            self.setting_rows = {}
            self.shipped_defaults = load_defaults()
            self.settings_store = self.dg.panel_settings_store()
        reset = self.Gtk.Button(label="Reset")
        reset.set_tooltip_text(
            f"Restore the demiArch default ({self.shipped_defaults[key]}). Press Apply to save it.")
        reset.get_accessible().set_name(f"Reset {title}")
        reset.connect("clicked", self.on_reset_row, key)
        row = self.dg.build_panel_setting_row(title, control, reset, subtitle or None)
        if advanced:
            row.demiarch_row_id = key  # Settings window Advanced list (#661)
        card.pack_start(row, False, False, 0)
        self.setting_rows[key] = row
        self.dg.set_setting_row_modified(row, row.modified_indicator, reset, False)
        self.watch_row(row, key)
        return row

    def sync_setting_rows(self):
        for key, row in getattr(self, "setting_rows", {}).items():
            default = self.shipped_defaults[key]
            value = self.model.pending.get(key, default)
            if key in self.model.invalid:
                modified = True
            else:
                kind = KEYS[key][0]
                try:
                    value = validate(key, value or "") if kind == "color" else value
                    default = validate(key, default or "") if kind == "color" else default
                except SettingsError:
                    pass
                store = self.settings_store
                modified = store.setting_is_modified(
                    key, {key: value},
                    option={"type": "int" if kind == "int" else "text", "default": default})
            self.dg.set_setting_row_modified(
                row, row.modified_indicator, row.reset_button, modified,
                animate=not self.loading and row.get_mapped())

    def combo_row(self, card, title, values, key):
        combo = self.Gtk.ComboBoxText()
        for v in values:
            combo.append(v, v)
        combo.connect("changed", self.on_combo, key)
        self.setting_row(card, title, key, combo)
        return combo

    def spin_row(self, card, title, lo, hi, key):
        spin = self.Gtk.SpinButton.new_with_range(lo, hi, 1)
        spin.set_digits(0)
        spin.connect("value-changed", self.on_spin, key)
        self.setting_row(card, title, key, spin, advanced=True)
        return spin

    def switch_row(self, card, title, subtitle, key):
        switch = self.Gtk.Switch()
        switch.set_valign(self.Gtk.Align.CENTER)
        switch.connect("state-set", self.on_switch, key)
        self.setting_row(card, title, key, switch, subtitle)
        return switch

    # ------------------------------------------------------------------ live preview
    def preview_settings(self):
        """The settings as the controls show them now, including edits not saved yet."""
        try:
            values = dict(current_settings(self.path))
        except (SettingsError, OSError):
            values = dict(load_defaults())
        # ly options this window does not edit, such as the box title.
        try:
            if os.path.isfile(DEFAULTS_FILE):
                for k, v in parse_values(read_lines(DEFAULTS_FILE)).items():
                    values.setdefault(k, v)
            for k, v in parse_values(read_lines(self.path)).items():
                if k not in values:
                    values[k] = v
        except OSError:
            pass
        if not hasattr(self, "switches"):
            return values
        if self.model.pending:
            values.update(self.model.pending)
            return values
        if self.animation.get_active_id():
            values["animation"] = self.animation.get_active_id()
        values["animation_frame_delay"] = str(self.frame_delay.get_value_as_int())
        values["animation_timeout_sec"] = str(self.timeout.get_value_as_int())
        for key, (entry, _button) in self.colors.items():
            text = entry.get_text().strip()
            try:
                validate(key, text)
            except SettingsError:
                if key in self.preview_valid:
                    values[key] = self.preview_valid[key]
                continue
            self.preview_valid[key] = text
            values[key] = text
        if self.default_input.get_active_id():
            values["default_input"] = self.default_input.get_active_id()
        if self.bigclock.get_active_id():
            values["bigclock"] = self.bigclock.get_active_id()
        clock = self.clock.get_text()
        try:
            validate("clock", clock)
            self.preview_valid["clock"] = clock
            values["clock"] = clock
        except SettingsError:
            if "clock" in self.preview_valid:
                values["clock"] = self.preview_valid["clock"]
        for key, switch in self.switches.items():
            values[key] = "true" if switch.get_active() else "false"
        return values

    def update_preview(self, flash_key=None):
        if self.preview is None:
            return
        self.preview.set_settings(self.preview_settings())
        if flash_key is not None and not self.loading:
            import ly_preview
            region = ly_preview.KEY_REGION.get(flash_key)
            if region:
                self.preview.flash(region)

    def on_preview_entry(self, _entry, key):
        if not self.can_edit():
            return
        text = _entry.get_text()
        valid = self.model.set(key, text)
        if valid:
            self.preview_valid[key] = self.model.pending[key]
        self.staged(key)
        if valid and key in self.colors:
            normalized = validate(key, text)
            hexcolor = ly_color_to_hex(normalized)
            if hexcolor:
                rgba = self.Gdk.RGBA()
                if rgba.parse(hexcolor):
                    self.loading = True
                    try:
                        self.colors[key][1].set_rgba(rgba)
                    finally:
                        self.loading = False

    def resize_preview(self, _frame, allocation):
        if self.preview is None or self.closed or getattr(self.preview, "_destroyed", False):
            return
        if allocation.width <= 0 or allocation.height <= 0:
            return
        natural_w, natural_h = self.preview.preview.natural_size
        height = round(allocation.width * natural_h / natural_w)
        top = self.win.get_toplevel()
        limit = 320
        if isinstance(top, self.Gtk.Window) and top.get_allocated_height() > 1:
            limit = min(limit, max(180, int(top.get_allocated_height() * 0.40)))
        height = max(180, min(height, limit))
        if self.preview.get_size_request()[1] == height:
            return
        # Defer set_size_request out of size-allocate to avoid re-entrant GTK layout.
        self._pending_preview_height = height
        if self._resize_idle is None:
            self._resize_idle = self.GLib.idle_add(self._apply_preview_resize)

    def _apply_preview_resize(self):
        self._resize_idle = None
        if self.closed or self.preview is None or getattr(self.preview, "_destroyed", False):
            return False
        height = self._pending_preview_height
        if height is not None and self.preview.get_size_request()[1] != height:
            self.preview.set_size_request(320, height)
        return False

    def detach_preview_pointer(self):
        window = getattr(self, "preview_pointer_window", None)
        if window is not None:
            for handler in self.preview_pointer_handlers:
                if window.handler_is_connected(handler):
                    window.disconnect(handler)
        self.preview_pointer_window = None
        self.preview_pointer_handlers = []

    def attach_preview_pointer(self, *_args):
        top = self.win.get_toplevel()
        window = top if isinstance(top, self.Gtk.Window) else None
        if window is self.preview_pointer_window:
            return
        self.detach_preview_pointer()
        if window is None or self.closed:
            return
        # Labels and boxes have no GdkWindow of their own, so follow the pointer on the
        # whole window and find the row under it.
        window.add_events(self.Gdk.EventMask.POINTER_MOTION_MASK
                          | self.Gdk.EventMask.ENTER_NOTIFY_MASK
                          | self.Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.preview_pointer_window = window
        self.preview_pointer_handlers = [
            window.connect(signal, self.on_preview_pointer)
            for signal in ("motion-notify-event", "enter-notify-event", "leave-notify-event")
        ]
        self.preview_pointer_handlers.append(
            window.connect("set-focus", self.on_preview_focus)
        )

    def _region_for_widget(self, widget):
        w = widget
        while w is not None:
            region = getattr(w, "ly_preview_region", None)
            if region is not None:
                return region
            if w is self.win:
                break
            w = w.get_parent()
        return None

    def on_preview_focus(self, window, focus_widget):
        if self.closed or self.preview is None or window is not self.preview_pointer_window:
            return
        if window is not None:
            if not window.get_realized():
                return
            if focus_widget is not None and not focus_widget.get_realized():
                return
        self.preview.set_hover(self._region_for_widget(focus_widget))

    def on_preview_pointer(self, window, event):
        if self.closed or self.preview is None or window is not self.preview_pointer_window:
            return False
        if not window.get_realized():
            return False
        Gdk = self.Gdk
        gw = window.get_window()
        source = getattr(event, "window", None)
        if gw is None or source is None or gw.is_destroyed() or source.is_destroyed():
            return False
        if event.type == Gdk.EventType.LEAVE_NOTIFY:
            if source == gw and event.detail not in (Gdk.NotifyType.INFERIOR,):
                self.preview.set_hover(None)
            return False

        def contains(widget, ex, ey):
            if not widget.get_realized() or not widget.get_mapped():
                return False
            point = widget.translate_coordinates(window, 0, 0)
            if point is None:
                return False
            a = widget.get_allocation()
            return point[0] <= ex < point[0] + a.width and point[1] <= ey < point[1] + a.height

        try:
            x, y = float(event.x), float(event.y)
            for _ in range(32):
                if source is None or source == gw or source.is_destroyed():
                    break
                dx, dy = source.get_position()
                x += dx
                y += dy
                source = source.get_parent()
        except Exception:
            return False
        if source != gw:
            return False
        hovered = None
        if contains(self.preview_scroll, x, y):
            for row, _key, region in self.preview_rows:
                if contains(row, x, y):
                    hovered = region
                    break
        # Keep a focused row highlighted when GTK sends enter events without matching a row.
        if hovered is not None:
            self.preview.set_hover(hovered)
        elif event.type == Gdk.EventType.MOTION_NOTIFY:
            self.preview.set_hover(None)
        return False

    def watch_row(self, row, key):
        """Highlight the part of the preview a setting changes while its row is hovered
        or one of its controls has focus."""
        if self.preview is None:
            return
        import ly_preview
        region = ly_preview.KEY_REGION.get(key)
        self.preview_rows.append((row, key, region))
        row.ly_preview_region = region

    # ------------------------------------------------------------------ state
    def command(self, args):
        return [sys.executable or "python3", os.path.realpath(__file__), "--config", self.path, *args]

    def reload(self):
        self.loading = True
        try:
            s = current_settings(self.path)
        except (SettingsError, OSError) as err:
            self.win.set_status(str(err), error=True)
            self.loading = False
            self.sync_actions()
            return False
        self.settings = s
        self.model.load(s)
        self.render_controls()
        self.sync_actions()
        return True

    def render_controls(self):
        self.loading = True
        try:
            s = self.model.pending
            self.preview_valid = {k: s[k] for k in (*self.COLOR_KEYS, "clock") if k in s}
            self.animation.set_active_id(s["animation"] if s["animation"] in ANIMATIONS else None)
            self.frame_delay.set_value(int(s["animation_frame_delay"]) if s["animation_frame_delay"].isdigit() else 5)
            self.timeout.set_value(int(s["animation_timeout_sec"]) if s["animation_timeout_sec"].isdigit() else 0)
            for key, (entry, button) in self.colors.items():
                entry.set_text(s[key])
                hexcolor = ly_color_to_hex(s[key])
                rgba = self.Gdk.RGBA()
                rgba.parse(hexcolor or "#000000")
                button.set_rgba(rgba)
            self.default_input.set_active_id(s["default_input"])
            self.bigclock.set_active_id(s["bigclock"])
            self.clock.set_text(s["clock"])
            for key, switch in self.switches.items():
                switch.set_active(s[key] == "true")
                switch.set_state(s[key] == "true")
            self.update_preset_label()
        finally:
            self.loading = False
        self.update_preview()

    def update_preset_label(self):
        preset = matching_preset(self.model.pending)
        self.preset_label.set_text(f"Current preset: {preset}" if preset else "Current preset: custom")

    def sync_actions(self):
        if not hasattr(self, "switches") or not hasattr(self, "actions"):
            return
        model = self.model
        self.busy = self.flow in ("password", "wrong_password", "applying", "cancelling")
        prompting = self.flow in ("password", "wrong_password")
        applying = self.flow in ("applying", "cancelling")
        self.apply_button.set_visible(not prompting and not applying)
        self.auth.set_visible(prompting)
        self.applying_box.set_visible(applying)
        if applying:
            self.applying_spinner.start()
        else:
            self.applying_spinner.stop()
        self.discard_button.set_visible(model.dirty)
        self.discard_button.set_sensitive(not applying)
        self.apply_button.set_sensitive(model.dirty and not model.invalid and not self.busy)
        editable = not self.busy
        self.settings_scroll.set_sensitive(editable)
        self.sync_setting_rows()
        if self.reset_button is not None:
            self.reset_button.set_sensitive(editable)

        if self.apply_message:
            text = self.apply_message
        elif model.invalid:
            text = "Invalid value: " + next(iter(model.invalid.values()))
        elif model.resetting:
            text = "Defaults will be restored when you press Apply."
        elif model.dirty:
            text = "Unapplied changes. The preview shows them, but they are not saved."
        else:
            text = "No unapplied changes"
        self.apply_status.set_text(text)
        ctx = self.apply_status.get_style_context()
        if not getattr(self, "_error_css", False):
            self._error_css = True
            try:
                colors = self.dg.palette()
                urgent = colors["urgent"]
                from gi.repository import Gtk
                provider = Gtk.CssProvider()
                provider.load_from_data((".demiarch-ly-apply-error.error { color: %s; font-weight: bold; }" % urgent).encode())
                self.apply_status.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
                ctx.add_class("demiarch-ly-apply-error")
            except (AttributeError, KeyError, TypeError):
                pass
        if self.flow in ("wrong_password", "failed") or (model.invalid and not self.busy):
            ctx.add_class("error")
        else:
            ctx.remove_class("error")

    def set_flow(self, flow, message=""):
        self.flow = flow
        self.apply_message = message
        self.sync_actions()

    def staged(self, key=None):
        self.flow = "idle" if not self.model.dirty else "pending"
        self.apply_message = ""
        self.update_preset_label()
        self.update_preview(key)
        self.sync_actions()

    def can_edit(self):
        return not self.loading and not self.closed and not self.busy

    # ------------------------------------------------------------------ apply
    def on_apply(self, *_args):
        if self.closed or self.busy:
            return
        for spin in (self.frame_delay, self.timeout):
            spin.update()
        if not self.model.dirty:
            return
        if self.model.invalid:
            self.sync_actions()
            return
        self.auth_attempts = 0
        self.auth_cancelled = False
        self.discard_after_cancel = False
        self.auth_respond = None
        self._pending_password = None
        if os.geteuid() != 0 and not (writable(self.path) and writable(overrides_path(self.path))):
            self.auth_attempts = 1
            self.auth_entry.set_text("")
            self.set_flow("password", "Enter your password to save the login screen settings.")
            self.auth_entry.grab_focus()
        else:
            # A user-owned custom config needs no elevation.
            self.start_apply(elevated=False)

    def on_discard(self, *_args):
        if self.closed:
            return
        if self.apply_running:
            if self.flow == "wrong_password":
                self._cancel_running(discard=True)
            return
        self.auth_entry.set_text("")
        self._pending_password = None
        if self.reload():
            self.set_flow("idle", "Changes discarded.")
        else:
            self.set_flow("failed", "Failed: could not read the saved login screen settings.")

    def start_apply(self, elevated):
        """The window's single save step: all pending changes go to one command."""
        if self.closed or self.apply_running:
            return
        try:
            args = self.model.command_args()
        except SettingsError as err:
            self.set_flow("failed", f"Failed: {err}")
            return
        self.auth_rejected = False
        self.auth_cancelled = False
        self.set_flow("applying", "Applying login screen changes…")
        cmd = self.command(args)
        env = None
        try:
            if elevated:
                password = self._pending_password
                server = AskpassIpcServer(lambda prompt, respond: self._answer_askpass(respond))
                self.askpass_server = server
                self.askpass_wrapper = create_askpass_wrapper(server.socket_path)
                env = dict(os.environ)
                env["SUDO_ASKPASS"] = self.askpass_wrapper
                self._pending_password = password
                # Ignore cached sudo credentials for this command so the password entered
                # here is checked. This does not remove the user's existing sudo timestamp.
                cmd = ["sudo", "-k", "-A", *cmd]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                                    errors="replace", env=env)
        except OSError as err:
            self._pending_password = None
            self.teardown_askpass()
            self.set_flow("failed", f"Failed: {err.strerror or 'could not start saving'}")
            return
        self.proc = proc
        self.apply_running = True

        def worker():
            try:
                _out, err = proc.communicate(timeout=900)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                proc.communicate()
                rc, err = 1, "saving took too long"
            except (OSError, ValueError) as exc:
                rc, err = 1, str(exc)
            self.GLib.idle_add(self.apply_done, rc, err or "")

        threading.Thread(target=worker, daemon=True).start()

    def _answer_askpass(self, respond):
        """Called from the askpass server thread. A second request means sudo rejected
        the password; keep that request open for the retry or cancel it."""
        if self.closed or self.auth_cancelled:
            respond(False)
            return
        password = self._pending_password
        if password is not None:
            self._pending_password = None
            respond(True, password)
            return
        self.auth_rejected = True
        self.GLib.idle_add(self._show_wrong_password, respond)

    def _show_wrong_password(self, respond):
        if self.closed or self.auth_cancelled or not self.apply_running:
            respond(False)
            return False
        self.auth_respond = respond
        self.auth_attempts += 1
        self.auth_entry.set_text("")
        self.set_flow("wrong_password", "Wrong password. Try again.")
        self.auth_entry.grab_focus()
        return False

    def apply_done(self, rc, err):
        self.proc = None
        self.apply_running = False
        self.auth_respond = None
        self._pending_password = None
        self.teardown_askpass()
        if self.closed:
            return False
        if rc == 0:
            if self.reload():
                self.set_flow("applied", "Applied")
            else:
                self.model.load(dict(self.model.pending))
                self.set_flow("applied", "Applied")
            return False
        if self.auth_cancelled:
            if self.discard_after_cancel:
                self.discard_after_cancel = False
                if self.reload():
                    self.set_flow("idle", "Changes discarded.")
                else:
                    self.set_flow("failed", "Failed: could not read the saved login screen settings.")
            else:
                self.set_flow("pending", "Not saved. Your changes are still pending.")
            return False
        lower = err.lower()
        wrong = self.auth_rejected or any(
            marker in lower for marker in (
                "sorry, try again", "incorrect password", "authentication failure",
                "wrong password",
            )
        )
        if wrong:
            self.auth_attempts += 1
            self.auth_entry.set_text("")
            self.set_flow("wrong_password", "Wrong password. Try again.")
            self.auth_entry.grab_focus()
        else:
            lines = [line.strip() for line in err.splitlines() if line.strip()]
            reason = (lines[-1] if lines else "could not save the login screen settings")
            reason = reason.replace("ly-settings: ", "")
            if len(reason) > 180:
                reason = reason[:177] + "…"
            self.set_flow("failed", f"Failed: {reason}")
        return False

    def teardown_askpass(self):
        if self.askpass_server is not None:
            self.askpass_server.close()
            self.askpass_server = None
        cleanup_askpass_wrapper(self.askpass_wrapper)
        self.askpass_wrapper = None

    def on_auth_submit(self, *_args):
        if self.closed or self.flow not in ("password", "wrong_password"):
            return
        password = self.auth_entry.get_text()
        self.auth_entry.set_text("")
        if not password:
            self.set_flow(self.flow, "Enter your password or press Cancel.")
            self.auth_entry.grab_focus()
            return
        respond = self.auth_respond
        if respond is not None:
            self.auth_respond = None
            self.auth_rejected = False
            self.set_flow("applying", "Applying login screen changes…")
            respond(True, password)
        else:
            self._pending_password = password
            self.start_apply(elevated=True)
        password = ""

    def _cancel_running(self, discard=False):
        self.auth_cancelled = True
        self.discard_after_cancel = discard
        self.auth_entry.set_text("")
        self._pending_password = None
        respond = self.auth_respond
        self.auth_respond = None
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        if respond is not None:
            respond(False)
        self.set_flow("cancelling", "Cancelling…")

    def on_auth_cancel(self, *_args):
        if self.flow not in ("password", "wrong_password"):
            return
        self.auth_entry.set_text("")
        if self.apply_running:
            self._cancel_running()
            return
        self._pending_password = None
        self.set_flow("pending", "Not saved. Your changes are still pending.")

    def on_destroy(self, *_args):
        self.closed = True
        self._pending_password = None
        src = self._resize_idle
        self._resize_idle = None
        if src is not None:
            self.GLib.source_remove(src)
        if self._hierarchy_handler is not None and self.win.handler_is_connected(self._hierarchy_handler):
            self.win.disconnect(self._hierarchy_handler)
            self._hierarchy_handler = None

        if hasattr(self, "preview_pointer_window"):
            self.detach_preview_pointer()
        respond = self.auth_respond
        self.auth_respond = None
        if respond is not None:
            respond(False)
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self.teardown_askpass()

    # ------------------------------------------------------------------ actions
    def stage(self, key, value):
        if not self.can_edit():
            return
        self.model.set(key, value)
        self.staged(key)

    def on_reset_row(self, _button, key):
        if not self.can_edit():
            return
        self.model.set(key, self.shipped_defaults[key])
        self.render_controls()
        self.staged(key)

    def on_preset(self, _b, name):
        if not self.can_edit():
            return
        for key, value in PRESETS[name].items():
            self.model.set(key, value)
        self.render_controls()
        self.staged("animation")
        if self.preview is not None:
            self.preview.flash("animation")

    def on_combo(self, combo, key):
        if combo.get_active_id():
            self.stage(key, combo.get_active_id())

    def on_spin(self, spin, key):
        self.stage(key, str(int(spin.get_value())))

    def on_switch(self, _s, state, key):
        if self.can_edit():
            value = "true" if state else "false"
            self.model.set(key, value)
            self.staged(key)
        return False

    def on_color_entry(self, entry, key):
        self.stage(key, entry.get_text())

    def on_color_button(self, button, key):
        if not self.can_edit():
            return
        c = button.get_rgba()
        value = "#%02x%02x%02x" % (round(c.red * 255), round(c.green * 255), round(c.blue * 255))
        normalized = validate(key, value)
        self.preview_valid[key] = normalized
        self.loading = True
        try:
            self.colors[key][0].set_text(normalized)
        finally:
            self.loading = False
        self.stage(key, normalized)

    def on_clock(self, entry):
        self.stage("clock", entry.get_text())

    def on_reset(self, _b=None):
        if not self.can_edit():
            return
        self.model.reset(has_overrides=os.path.lexists(overrides_path(self.path)))
        self.render_controls()
        self.staged()


def gui(path):
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
    except (ImportError, ValueError) as err:
        print(f"ly-settings: GTK3 is not available ({err}); use ly-settings.sh instead", file=sys.stderr)
        return 1
    dg.init()
    app = LoginScreenSettings(dg, Gtk, Gdk, GLib, path)
    app.win.show_all()
    app.sync_actions()
    Gtk.main()
    return 0


def main(argv):
    if "--askpass-ipc" in argv[1:]:
        idx = argv.index("--askpass-ipc")
        prompt = argv[idx + 1] if len(argv) > idx + 1 else ""
        return run_askpass_ipc(os.environ.get("DEMIARCH_LY_ASKPASS_SOCKET", ""), prompt)
    args = list(argv[1:])
    explicit = None
    if "--config" in args:
        i = args.index("--config")
        if i + 1 >= len(args):
            print("ly-settings: --config needs a path", file=sys.stderr)
            return 1
        explicit = args[i + 1]
        del args[i:i + 2]
    path = config_path(explicit)
    try:
        if "--dump" in args:
            s = current_settings(path)
            s["preset"] = matching_preset(s)
            s["config"] = path
            print(json.dumps(s, indent=2))
            return 0
        if not args:
            return gui(path)
        return cli(args, path)
    except SettingsError as err:
        print(f"ly-settings: {err}", file=sys.stderr)
        return err.code
    except PermissionError as err:
        print(f"ly-settings: {err.filename} is not writable; run this command with sudo", file=sys.stderr)
        return EXIT_NEEDS_ROOT


if __name__ == "__main__":
    sys.exit(main(sys.argv))
