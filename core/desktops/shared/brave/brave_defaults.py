#!/usr/bin/env python3
"""Brave Origin defaults that follow demiArch until the user changes them (#593).

  brave_defaults.py status [--json]
  brave_defaults.py apply [--dry-run]
  brave_defaults.py policies          print the recommended policies as JSON
  brave_defaults.py initial           print the initial_preferences for a new profile

Settings that Brave supports as policies ship as recommended policies, which Brave treats
as defaults the user can still change. The other settings live in the profile's
Default/Preferences. For each of those keys:

  - not shipped before, and not set or still Brave Origin's own default: the demiArch default
    is written;
  - after that, still the value demiArch shipped last time: the new default is written;
  - anything else: the user changed it, so it is left alone;
  - a key demiArch no longer ships: left as it is.

The values demiArch shipped last time are kept in
~/.local/state/demiarch/brave-defaults.json, and the last merge is logged on one line in
~/.local/state/demiarch/brave-defaults.log. Preferences is only written while Brave Origin
is not running, because Brave rewrites it when it exits. A profile that does not exist yet
is seeded by Brave itself from initial_preferences next to its program.
"""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.realpath(__file__))
DEFAULTS = os.environ.get("DEMIARCH_BRAVE_DEFAULTS", os.path.join(HERE, "defaults.json"))
MISSING = object()


def home():
    return os.environ.get("HOME") or os.path.expanduser("~")


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config")


def state_home():
    return os.path.join(home(), ".local", "state")


def preferences_path():
    return os.environ.get("DEMIARCH_BRAVE_PREFERENCES") or os.path.join(
        config_home(), "BraveSoftware", "Brave-Origin", "Default", "Preferences")


def shipped_path():
    return os.path.join(state_home(), "demiarch", "brave-defaults.json")


def log_path():
    return os.path.join(state_home(), "demiarch", "brave-defaults.log")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path, data, mode=None):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".brave-defaults.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write("\n")
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def get_key(tree, dotted):
    node = tree
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return MISSING
        node = node[part]
    return node


def set_key(tree, dotted, value):
    parts = dotted.split(".")
    node = tree
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def same(a, b):
    if a is MISSING or b is MISSING:
        return False
    # True == 1 in Python; JSON booleans and numbers are different values here.
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    return a == b


def brave_running():
    override = os.environ.get("DEMIARCH_BRAVE_RUNNING")
    if override in ("0", "1"):
        return override == "1"
    try:
        rc = subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "brave"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    except FileNotFoundError:
        return False
    return rc == 0


def load_defaults():
    data = load_json(DEFAULTS, {})
    prefs = {}
    for key, entry in data.get("preferences", {}).items():
        prefs[key] = (entry["value"], entry.get("upstream", MISSING))
    return prefs, data.get("recommended_policies", {})


def plan():
    """Return (rows, prefs, exists). Each row: key, state, current, target."""
    defaults, _ = load_defaults()
    path = preferences_path()
    exists = os.path.exists(path)
    prefs = load_json(path, {}) if exists else {}
    shipped_data = load_json(shipped_path(), None)
    shipped = (shipped_data or {}).get("preferences", {})
    rows = []
    for key in sorted(defaults):
        value, upstream = defaults[key]
        current = get_key(prefs, key) if exists else MISSING
        last = shipped.get(key, MISSING)
        if not exists:
            state = "new profile"
        elif same(current, value):
            state = "applied"
        elif key in shipped:
            # Shipped before: untouched only while it is still what demiArch shipped.
            state = "update" if same(current, last) else "changed by user"
        elif current is MISSING or same(current, upstream):
            # New to demiArch: apply when unset or still Brave Origin's own default.
            state = "update"
        else:
            state = "changed by user"
        rows.append({"key": key, "state": state,
                     "current": None if current is MISSING else current,
                     "default": value})
    return rows, prefs, exists


def cmd_status(as_json):
    rows, _, exists = plan()
    _, policies = load_defaults()
    running = brave_running()
    last = ""
    try:
        with open(log_path(), encoding="utf-8") as f:
            last = f.read().strip()
    except FileNotFoundError:
        pass
    if as_json:
        print(json.dumps({"profile": preferences_path(), "profile_exists": exists,
                          "brave_running": running, "settings": rows,
                          "recommended_policies": policies, "last_merge": last},
                         indent=2, sort_keys=True))
        return 0
    print(f"Brave Origin profile: {preferences_path()}"
          + ("" if exists else " (not created yet; a new profile starts with the defaults)"))
    print(f"Brave Origin running: {'yes (settings are applied after it closes)' if running else 'no'}")
    for row in rows:
        print(f"  {row['key']}: {row['state']} (now {json.dumps(row['current'])},"
              f" default {json.dumps(row['default'])})")
    for name in sorted(policies):
        print(f"  policy {name}: recommended {json.dumps(policies[name])}")
    print(f"Last merge: {last or 'none yet'}")
    return 0


def cmd_apply(dry_run):
    rows, prefs, exists = plan()
    defaults, _ = load_defaults()
    changes = [r for r in rows if r["state"] == "update"]
    if brave_running():
        print(f"Brave Origin is running, so {len(changes)} setting(s) wait until it is closed.")
        return 0
    if not exists:
        print("No Brave Origin profile yet; a new profile starts with the defaults.")
        if not dry_run:
            # Remember what initial_preferences will seed, for later merges.
            record(defaults, 0, 0)
        return 0
    if not changes:
        kept = sum(1 for r in rows if r["state"] == "changed by user")
        print(f"Brave Origin defaults are up to date ({kept} changed by the user, left alone).")
        if not dry_run:
            record(defaults, 0, kept)
        return 0
    for r in changes:
        print(f"{'would set' if dry_run else 'set'} {r['key']} = {json.dumps(r['default'])}"
              f" (was {json.dumps(r['current'])})")
    if dry_run:
        return 0
    path = preferences_path()
    mode = os.stat(path).st_mode & 0o777
    for r in changes:
        set_key(prefs, r["key"], r["default"])
    write_json(path, prefs, mode)
    kept = sum(1 for r in rows if r["state"] == "changed by user")
    record(defaults, len(changes), kept)
    print(f"Applied {len(changes)} Brave Origin default(s); {kept} changed by the user, left alone.")
    return 0


def record(defaults, changed, kept):
    write_json(shipped_path(), {"preferences": {k: v for k, (v, _) in defaults.items()}})
    os.makedirs(os.path.dirname(log_path()), exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with open(log_path(), "w", encoding="utf-8") as f:
        f.write(f"{stamp} applied {changed}, kept {kept} changed by the user\n")


def cmd_policies():
    _, policies = load_defaults()
    print(json.dumps(policies, indent=2, sort_keys=True))
    return 0


def cmd_initial():
    defaults, _ = load_defaults()
    tree = {}
    for key, (value, _) in defaults.items():
        set_key(tree, key, value)
    print(json.dumps(tree, indent=2, sort_keys=True))
    return 0


def main(argv):
    cmd = argv[0] if argv else "status"
    args = argv[1:]
    if cmd in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    if cmd == "status" and all(a == "--json" for a in args):
        return cmd_status("--json" in args)
    if cmd == "apply" and all(a == "--dry-run" for a in args):
        return cmd_apply("--dry-run" in args)
    if cmd == "policies" and not args:
        return cmd_policies()
    if cmd == "initial" and not args:
        return cmd_initial()
    print(f"brave: unknown command or option: {' '.join(argv)}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError) as err:
        print(f"brave: {err}", file=sys.stderr)
        sys.exit(1)
