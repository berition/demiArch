#!/usr/bin/env python3
"""demiArch themed new-tab page: install, migrate, and turn on or off."""
import argparse
import fcntl
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.environ.get("DEMIARCH_ROOT") or os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
HOME = os.environ.get("HOME") or os.path.expanduser("~")
DEST = os.environ.get("DEMIARCH_DESTDIR", "")

SOCKET = "demiarch-newtab.socket"
SERVICE = "demiarch-newtab.service"
LEGACY = ("matugen-gradient.path", "matugen-gradient.service", "matugen-gradient-server.service")
URL = "http://127.0.0.1:8741/"

SERVE = os.path.join(HOME, ".local", "share", "demiarch", "newtab")
OLD = os.path.join(HOME, ".local", "share", "matugen-gradient")
UNITS = os.path.join(HOME, ".config", "systemd", "user")
STATE = os.path.join(HOME, ".local", "state", "demiarch")
MARKER = os.path.join(STATE, "newtab-migrated")
PENDING = os.path.join(STATE, "newtab-migration-pending")
LOG = os.path.join(STATE, "newtab.log")
SETTING = os.path.join(HOME, ".config", "demiarch", "newtab.json")
SYSTEM = os.path.join(DEST + "/usr/share/demiarch/newtab")
SOCKET_FILE = os.path.join(DEST + "/usr/lib/systemd/user", SOCKET)

FALLBACK = """/* Colors for the local new-tab page, written by matugen. Do not edit; it is rewritten. */
:root {
  --gradient-start: #140c0b; /* surface_container_lowest */
  --gradient-end: #3d3230; /* surface_container_highest */
}
"""


def exists(path):
    return os.path.lexists(path)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def write_text(path, text):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    if os.path.islink(path):
        raise RuntimeError(f"refusing to write through the symlink {path}")
    fd, tmp = tempfile.mkstemp(prefix=".newtab-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if exists(tmp):
            os.unlink(tmp)


def unique(path):
    candidate, n = path, 1
    while exists(candidate):
        candidate = f"{path}.{n}"
        n += 1
    return candidate


def enabled_setting():
    try:
        with open(SETTING, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return True
    if not isinstance(data, dict) or not isinstance(data.get("enabled"), bool):
        raise RuntimeError(f"{SETTING} must contain {{\"enabled\": true}} or {{\"enabled\": false}}")
    return data["enabled"]


def systemctl(*args, check=False):
    try:
        result = subprocess.run(["systemctl", "--user", *args], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        if check:
            raise RuntimeError(f"systemctl --user {' '.join(args)}: {exc}") from exc
        return subprocess.CompletedProcess(args, 1, "", str(exc))
    if check and result.returncode:
        raise RuntimeError(f"systemctl --user {' '.join(args)} failed: "
                           + (result.stderr.strip() or result.stdout.strip() or str(result.returncode)))
    return result


def online():
    return systemctl("show-environment").returncode == 0


def log(action, result):
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    write_text(LOG, f"{stamp} {action}: {result}\n")


def backup_entry(path):
    folder = os.path.join(STATE, "backups", datetime.now().strftime("%Y%m%d-%H%M%S"), "newtab")
    os.makedirs(folder, exist_ok=True)
    dest = unique(os.path.join(folder, os.path.basename(path)))
    shutil.move(path, dest)
    print(f"saved {path} in {dest}")


def prepare(write_fallback=True):
    if os.path.islink(SERVE):
        raise RuntimeError(f"refusing to use the symlink {SERVE} as the new-tab directory")
    os.makedirs(SERVE, exist_ok=True)
    index = os.path.join(SERVE, "index.html")
    target = os.path.join(SYSTEM, "index.html")
    if not (os.path.islink(index) and os.readlink(index) == target):
        if exists(index):
            backup_entry(index)
        os.symlink(target, index)
    css = os.path.join(SERVE, "gradient.css")
    if exists(css) and (os.path.islink(css) or not os.path.isfile(css)):
        backup_entry(css)
    if write_fallback and not exists(css):
        write_text(css, FALLBACK)
    for name in os.listdir(SERVE):
        if name not in ("index.html", "gradient.css"):
            backup_entry(os.path.join(SERVE, name))


def legacy_units():
    return [u for u in LEGACY if exists(os.path.join(UNITS, u))]


def remove_enable_links(units):
    if not os.path.isdir(UNITS):
        return
    for folder in os.listdir(UNITS):
        if folder.endswith(".wants") or folder.endswith(".requires"):
            for unit in units:
                link = os.path.join(UNITS, folder, unit)
                if exists(link):
                    os.unlink(link)


def backup_custom_page():
    old = os.path.join(OLD, "index.html")
    if not exists(old):
        return
    data = read_bytes(old)
    if data == read_bytes(os.path.join(SYSTEM, "index.html")):
        return
    base = old + ".bak"
    n = 0
    candidate = base
    while exists(candidate):
        if os.path.isfile(candidate) and not os.path.islink(candidate) and read_bytes(candidate) == data:
            print(f"customized new-tab page is already saved in {candidate}")
            return
        n += 1
        candidate = f"{base}.{n}"
    with open(candidate, "xb") as f:
        f.write(data)
    print(f"saved the customized new-tab page {old} in {candidate}")


def retire_legacy(live):
    os.makedirs(STATE, exist_ok=True)
    write_text(PENDING, "legacy\n")
    backup_custom_page()
    found = legacy_units()
    if live and found:
        # Stop the watcher first so it cannot start the old updater again.
        if LEGACY[0] in found:
            systemctl("disable", "--now", LEGACY[0], check=True)
        rest = [u for u in LEGACY[1:] if u in found]
        if rest:
            systemctl("disable", "--now", *rest, check=True)
    if live:
        for unit in LEGACY:
            if systemctl("is-active", "--quiet", unit).returncode == 0:
                systemctl("stop", unit, check=True)
                if systemctl("is-active", "--quiet", unit).returncode == 0:
                    raise RuntimeError(f"{unit} is still running; the new socket was not started")
    remove_enable_links(LEGACY)
    for unit in found:
        os.unlink(os.path.join(UNITS, unit))
    if live:
        systemctl("daemon-reload", check=True)


def enable_socket(live):
    if not os.path.isfile(SOCKET_FILE):
        raise RuntimeError(f"{SOCKET} is not installed; run demiarch update")
    if live:
        systemctl("daemon-reload", check=True)
        systemctl("enable", "--now", SOCKET, check=True)
    else:
        # Same link that systemctl --user enable writes; used during installation.
        folder = os.path.join(UNITS, "sockets.target.wants")
        os.makedirs(folder, exist_ok=True)
        link = os.path.join(folder, SOCKET)
        if not (os.path.islink(link) and os.readlink(link) == SOCKET_FILE):
            if exists(link):
                os.unlink(link)
            os.symlink(SOCKET_FILE, link)


def disable_units(live):
    if live:
        systemctl("disable", "--now", SOCKET, SERVICE, check=True)
    remove_enable_links((SOCKET, SERVICE))


POLICY = DEST + "/etc/brave/policies/recommended/demiarch-newtab.json"
POLICY_HELPER = DEST + "/usr/local/sbin/demiarch-newtab-policy"
AUTH = {"mode": "terminal"}
POLICY_CONTENT = b'{"HomepageLocation": "http://127.0.0.1:8741/", "HomepageIsNewTabPage": false}' + b"\n"


def policy_correct(on):
    if not on:
        return not exists(POLICY)
    return os.path.isfile(POLICY) and not os.path.islink(POLICY) and read_bytes(POLICY) == POLICY_CONTENT


def change_policy(on):
    """Change the homepage policy through the root-owned, fixed-purpose helper."""
    action = "on" if on else "off"
    env = dict(os.environ)
    if AUTH["mode"] == "gui":
        if not env.get("SUDO_ASKPASS"):
            raise RuntimeError("the Settings password prompt is not available")
        cmd = ["sudo", "-k", "-A", "--", POLICY_HELPER, action]
        stdin = subprocess.DEVNULL
    elif not sys.stdin.isatty():
        if env.get("SUDO_ASKPASS"):
            cmd = ["sudo", "-A", "--", POLICY_HELPER, action]
        else:
            cmd = ["sudo", "-n", "--", POLICY_HELPER, action]
        stdin = subprocess.DEVNULL
    else:
        cmd = ["sudo", "--", POLICY_HELPER, action]
        stdin = None
    capture = AUTH["mode"] == "gui" or not sys.stdin.isatty()
    try:
        result = subprocess.run(cmd, env=env, stdin=stdin, text=True,
                                stdout=subprocess.PIPE if capture else None,
                                stderr=subprocess.PIPE if capture else None)
    except OSError as exc:
        raise RuntimeError(f"could not run sudo: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or "").strip().splitlines()
        message = detail[-1] if detail else "authentication was cancelled or sudo failed"
        if cmd[1] == "-n" and (
            not detail
            or any(line.startswith("sudo:") or line.startswith("interactive authentication is required")
                   or "sudoers" in line or "may not run sudo" in line for line in detail)
        ):
            raise RuntimeError("This needs administrator rights. Run it from a terminal, or use Settings.")
        raise RuntimeError(f"could not change the Brave homepage policy: {message}")
    if not policy_correct(on):
        raise RuntimeError("the Brave homepage policy did not change")


def regenerate(deferred):
    css = os.path.join(SERVE, "gradient.css")
    if not deferred:
        script = os.path.join(HOME, ".config", "hypr", "wallpaper.sh")
        ok = False
        if os.access(script, os.X_OK):
            try:
                # Run only the color generation; the theme command also starts the watcher.
                state = os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state")
                current = os.path.join(state, "demiarch", "wallpaper-current")
                wallpaper = ""
                try:
                    with open(current, encoding="utf-8") as f:
                        wallpaper = f.readline().strip()
                except FileNotFoundError:
                    pass
                if not os.path.isfile(wallpaper):
                    wallpaper = os.path.join(HOME, ".config", "hypr", "wallpapers", "demiarch-default.jpg")
                if os.path.isfile(wallpaper):
                    ok = subprocess.run([script, "colors", wallpaper], timeout=30,
                                        stdin=subprocess.DEVNULL).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
        if not ok:
            print("could not regenerate the theme; using fallback colors until the next theme change",
                  file=sys.stderr)
    if not exists(css):
        write_text(css, FALLBACK)


def migrate(deferred=False):
    if exists(MARKER):
        return
    legacy = bool(legacy_units()) or exists(PENDING)
    if not enabled_setting():
        return
    live = online()
    prepare(write_fallback=not legacy)
    if legacy:
        retire_legacy(live)
    enable_socket(live)
    if legacy:
        regenerate(deferred)
    write_text(MARKER, "demiarch-newtab\n")
    if exists(PENDING):
        os.unlink(PENDING)
    log("migrate", "replaced the previous new-tab server" if legacy else "enabled the new-tab page")


def setup():
    prepare()
    if exists(MARKER) or not enabled_setting():
        return
    legacy = bool(legacy_units()) or exists(PENDING)
    if legacy:
        if os.environ.get("DEMIARCH_NEWTAB_DEFERRED") == "1":
            # Rebuild migrates after converge and then regenerates the colors once.
            return
        migrate()
        return
    migrate()


def status(as_json):
    on = enabled_setting()
    live = online()
    link = os.path.join(UNITS, "sockets.target.wants", SOCKET)
    enabled_link = os.path.islink(link)
    if live:
        socket_enabled = systemctl("is-enabled", SOCKET).stdout.strip() or "unknown"
        socket_active = systemctl("is-active", SOCKET).stdout.strip() or "unknown"
        service_active = systemctl("is-active", SERVICE).stdout.strip() or "unknown"
    else:
        socket_enabled = "enabled" if enabled_link else "disabled"
        socket_active = service_active = "unknown"
    last = ""
    try:
        with open(LOG, encoding="utf-8") as f:
            last = f.read().strip()
    except FileNotFoundError:
        pass
    data = {
        "enabled": on,
        "url": URL,
        "policy": policy_correct(True),
        "socket_enabled": socket_enabled,
        "socket_active": socket_active,
        "service_active": service_active,
        "migrated": exists(MARKER),
        "last_action": last,
    }
    if as_json:
        print(json.dumps(data, indent=2))
    else:
        print(f"Themed new-tab page: {'on' if on else 'off'}")
        print(f"Socket: {socket_enabled}, {socket_active} ({URL})")
        print(f"Server: {service_active}")
        print(f"Brave homepage policy: {'present' if policy_correct(True) else 'absent' if not exists(POLICY) else 'changed'}")
        print(f"Last action: {last or 'none yet'}")


def dry_migration(command):
    if command == "setup":
        print(f"would prepare {SERVE} with index.html and gradient.css")
    if exists(MARKER):
        return
    legacy = legacy_units()
    if not enabled_setting():
        return
    if legacy or exists(PENDING):
        print("would disable and remove the previous new-tab units, back up a customized page, "
              f"then enable {SOCKET} and regenerate the theme")
        return
    print(f"would enable and start {SOCKET}")


def toggle(on, dry_run):
    action = "on" if on else "off"
    policy_action = f"write {POLICY}" if on else f"remove {POLICY}"
    if dry_run:
        print(f"would {policy_action} with sudo")
        if on:
            if legacy_units():
                print("would disable and remove the previous new-tab units")
            print(f"would enable and start {SOCKET}")
        else:
            if legacy_units():
                print("would disable and remove the previous new-tab units")
            print(f"would disable and stop {SOCKET} and {SERVICE}")
        print(f"would save the themed new-tab page as {action}")
        return

    if on and not os.path.isfile(SOCKET_FILE):
        raise RuntimeError(f"{SOCKET} is not installed; run demiarch update")
    live = online()
    # Authenticate and change the policy first. If this fails, nothing else changes.
    change_policy(on)
    legacy = bool(legacy_units()) or exists(PENDING)
    if on:
        prepare()
        if legacy:
            retire_legacy(live)
        enable_socket(live)
        if legacy:
            regenerate(False)
    else:
        if legacy:
            retire_legacy(live)
        disable_units(live)
    write_text(SETTING, json.dumps({"enabled": on}) + "\n")
    if not exists(MARKER):
        write_text(MARKER, "demiarch-newtab\n")
    if exists(PENDING):
        os.unlink(PENDING)
    result = "Brave homepage policy written" if on else "Brave homepage policy removed"
    log(action, result)
    print(f"Themed new-tab page: {action}")
    print(result)
    print("Restart Brave to apply.")


def policy_state():
    """Which homepage policy state install and update should apply."""
    if not enabled_setting():
        return "off"
    if legacy_units() or exists(PENDING) or not exists(MARKER):
        return "pending"
    return "on"


def main(argv):
    if argv == ["policy-state"]:
        try:
            print(policy_state())
            return 0
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"demiarch newtab: {exc}", file=sys.stderr)
            return 1
    parser = argparse.ArgumentParser(prog="demiarch newtab",
        description="Turn the themed Brave Origin new-tab page on or off.")
    parser.add_argument("command", nargs="?", default="status",
                        choices=["status", "on", "off", "enable", "disable", "toggle",
                                 "setup", "migrate"])
    parser.add_argument("-n", "--dry-run", action="store_true", help="say what would change, change nothing")
    parser.add_argument("--json", action="store_true", help="print status as JSON")
    parser.add_argument("--deferred", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    AUTH["mode"] = "gui" if args.gui else "terminal"
    command = {"enable": "on", "disable": "off"}.get(args.command, args.command)
    if args.json and command != "status":
        parser.error("--json goes with status")
    if os.geteuid() == 0 and os.environ.get("SUDO_USER") not in (None, "", "root"):
        print("demiarch newtab: run this as your own account, not with sudo", file=sys.stderr)
        return 1
    dry = args.dry_run or os.environ.get("DEMIARCH_DRY_RUN", "") not in ("", "0")
    try:
        if command == "status":
            status(args.json)
            return 0
        if dry:
            if command in ("migrate", "setup"):
                dry_migration("rebuild" if command == "migrate" else "setup")
            else:
                on = (not enabled_setting()) if command == "toggle" else command == "on"
                toggle(on, True)
            return 0
        if command == "migrate" and exists(MARKER):
            return 0
        os.makedirs(STATE, exist_ok=True)
        lock_path = os.path.join(STATE, "newtab.lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if command == "setup":
                    setup()
                elif command == "migrate":
                    migrate(args.deferred)
                else:
                    on = (not enabled_setting()) if command == "toggle" else command == "on"
                    toggle(on, False)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                try:
                    log(command, f"failed: {exc}")
                except (OSError, RuntimeError):
                    pass
                raise
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"demiarch newtab: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
