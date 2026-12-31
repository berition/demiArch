#!/usr/bin/env python3
"""Settings MCP server: set_setting and its safety checks (#700)."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HYPR = os.path.join(ROOT, "core", "desktops", "shared", "hypr")

passed = 0
failed = 0
NL = "\n"


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"ok  {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


def isolated_env(home):
    env = os.environ.copy()
    for name in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY",
                 "DBUS_SESSION_BUS_ADDRESS", "LY_CONFIG"):
        env.pop(name, None)
    env.update({
        "HOME": home,
        "XDG_CONFIG_HOME": os.path.join(home, ".config"),
        "XDG_STATE_HOME": os.path.join(home, ".local", "state"),
        "XDG_DATA_HOME": os.path.join(home, ".local", "share"),
        "XDG_CACHE_HOME": os.path.join(home, ".cache"),
        "XDG_RUNTIME_DIR": os.path.join(home, "run"),
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    bindir = os.path.join(home, "bin")
    for folder in (env["XDG_CONFIG_HOME"], env["XDG_STATE_HOME"], env["XDG_RUNTIME_DIR"], bindir):
        os.makedirs(folder, mode=0o700, exist_ok=True)
    for name in ("hyprctl", "gsettings", "notify-send", "swaync-client", "systemctl", "pkill"):
        path = os.path.join(bindir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh" + NL + "exit 1" + NL)
        os.chmod(path, 0o755)
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    for theme in ("Adwaita", "SyntheticCursor"):
        for root in (os.path.join(home, ".icons"), os.path.join(env["XDG_DATA_HOME"], "icons")):
            folder = os.path.join(root, theme)
            os.makedirs(os.path.join(folder, "cursors"), exist_ok=True)
            with open(os.path.join(folder, "index.theme"), "w", encoding="utf-8") as fh:
                fh.write("[Icon Theme]" + NL + "Name=" + theme + NL)
    return env


def files(home):
    out = {}
    for base in (".config", ".icons", ".local/share"):
        root = os.path.join(home, base)
        for folder, _dirs, names in os.walk(root):
            for name in names:
                path = os.path.join(folder, name)
                if os.path.islink(path):
                    continue
                with open(path, "rb") as fh:
                    out[os.path.relpath(path, home)] = fh.read()
    return out


def parse_undo(call):
    assert call.startswith("set_setting(") and call.endswith(")"), call
    text = call[len("set_setting("):-1]
    decoder = json.JSONDecoder()
    args = {}
    while text:
        name, sep, text = text.partition("=")
        assert sep, call
        value, end = decoder.raw_decode(text)
        args[name.strip()] = value
        text = text[end:]
        if text.startswith(", "):
            text = text[2:]
    return args


def main():
    home = os.environ["HOME"]
    sys.path.insert(0, HYPR)
    import settings_adapters as adapters

    calls = []
    original = adapters.run

    def recording(argv, timeout=20):
        calls.append(list(argv))
        return original(argv, timeout=timeout)

    adapters.run = recording
    writer = adapters.Writer()

    def writes():
        return [
            argv for argv in calls
            if len(argv) > 2 and "set" in argv[2:5] and "--dry-run" not in argv
        ]

    cases = (
        ("general:gaps_in", 9, "hyprland-settings.sh"),
        ("decoration:shadow:offset", [4, 3], "hyprland-settings.sh"),
        ("bar/bar_height", 40, "bar.sh"),
        ("datetime/date-style", "iso", "clock"),
        ("notifications/popup-position", "top-left", "notifications.sh"),
        ("cursor/size", 32, "cursor-settings.py"),
        ("cursor/theme", "SyntheticCursor", "cursor-settings.py"),
        ("bar/rounding_power", 5, "bar.sh"),
        ("decoration:blur:passes", 1, "hyprland-settings.sh"),
    )

    before = files(home)
    for key, value, _backend in cases:
        entry = writer.registry.resolve(key)
        advanced = writer.is_advanced(entry)
        calls.clear()
        res = writer.set_setting(key, value, preview=True, allow_advanced=advanced)
        check(f"preview {key} returns values without writing",
              res.get("preview") is True and "new_value" in res and "undo" in res and not writes(),
              (res, writes()))
    check("preview writes nothing to config", files(home) == before, files(home).keys() ^ before.keys())

    for key, value, backend in cases:
        entry = writer.registry.resolve(key)
        advanced = writer.is_advanced(entry)
        initial = writer.current(entry)
        if key == "decoration:blur:passes" and initial == value:
            value = 3
        kwargs = {"allow_advanced": True} if advanced else {}
        calls.clear()
        res = writer.set_setting(key, value, **kwargs)
        applied = writes()
        check(f"apply {key} goes through {backend}",
              "error" not in res and len(applied) == 1
              and os.path.basename(applied[0][1]) == backend, (res, applied))
        check(f"apply {key} returns a short result",
              set(res) == {"old_value", "new_value", "type", "undo", "write_id"}
              and res.get("old_value") == initial and res.get("new_value") != initial, res)
        if "undo" in res:
            args = parse_undo(res["undo"])
            expected = {"key": entry["id"], "value": initial}
            if advanced:
                expected["allow_advanced"] = True
            check(f"undo {key} names the old value", args == expected, res["undo"])
            undone = writer.set_setting(**args)
            check(f"undo {key} restores the old value",
                  "error" not in undone and writer.current(entry) == initial, undone)

    saved = os.path.join(home, ".config", "demiarch", "hyprland-settings.json")
    res = writer.set_setting("general:gaps_in", 11, detail=True)
    try:
        with open(saved, encoding="utf-8") as fh:
            overrides = json.load(fh)
    except (OSError, ValueError):
        overrides = {}
    check("applied Hyprland value is saved by the backend",
          overrides.get("general:gaps_in") == 11 and res.get("backend") == "hyprland", res)
    if "undo" in res:
        writer.set_setting(**parse_undo(res["undo"]))

    before = files(home)
    calls.clear()
    for key, value in (
        ("general:gaps_in", "not a number"),
        ("bar/bar_height", -1000),
        ("datetime/hour", "13"),
        ("notifications/popup-position", "middle"),
        ("notifications/popup-position", "dry-run"),
        ("cursor/size", 500),
        ("cursor/theme", "NoSuchTheme"),
        ("misc:font_family", "--dry-run"),
    ):
        res = writer.set_setting(key, value)
        check(f"invalid value rejected: {key}={value!r}", "error" in res, res)

    for key, value in (("bar/rounding_power", 4), ("decoration:blur:passes", 2)):
        res = writer.set_setting(key, value)
        check(f"Advanced {key} refused without the flag",
              "error" in res and "Advanced" in res["error"], res)

    for key in ("dwindle:force_split", "windows/dwindle:force_split"):
        res = writer.set_setting(key, "top", allow_advanced=True)
        check(f"tiling key {key} refused",
              "error" in res and "tiling layout card" in res["error"], res)

    blocked = ("login/bg", "displays/resolution", "render:direct_scanout", "network/wifi",
               "bluetooth/power", "sound/output", "startup/startup-commands",
               "updates/automatic", "bar/reset", "cursor/import-theme")
    for key in blocked:
        res = writer.set_setting(key, "1", allow_advanced=True)
        check(f"protected key {key} refused",
              "error" in res and "unknown setting" not in res["error"], res)
    res = writer.set_setting("windows/desktop-mode", "tiling", allow_advanced=True)
    check("key outside the allowlist refused", "error" in res, res)
    res = writer.set_setting("bar/rounding_power", 4, allow_advanced="true")
    check("non-boolean flags refused", "error" in res, res)
    check("refused changes write nothing", files(home) == before and not writes(), writes())

    code, _out, err = original([
        "bash", os.path.join(HYPR, "hyprland-settings.sh"), "set", "dwindle:force_split", "top"])
    check("Hyprland CLI refuses tiling keys with exit 2", code == 2, (code, err))

    marker = os.path.join(home, "injected")
    tick = chr(96)
    text = "Sans; touch " + marker + "; $(echo literal) " + tick + "echo literal" + tick
    calls.clear()
    res = writer.set_setting("misc:font_family", text)
    check("shell metacharacters stay one argument",
          "error" not in res and res.get("new_value") == text
          and any(w[1].endswith("hyprland-settings.sh") and w[2:] == ["set", "misc:font_family", text]
                  for w in writes())
          and not os.path.exists(marker), res)
    if "undo" in res:
        undone = writer.set_setting(**parse_undo(res["undo"]))
        check("metacharacter change can be undone", "error" not in undone, undone)

    log = os.path.join(home, ".local", "state", "demiarch", "settings-mcp.log")
    records = []
    if os.path.isfile(log):
        with open(log, encoding="utf-8") as fh:
            records = [json.loads(line) for line in fh]
    check("audit log records applied changes", any(
        r.get("result") == "applied" and r.get("key") in ("general:gaps_in", "windows/gaps-in")
        and r.get("old_value") == 5 and r.get("new_value") == 9 for r in records), records[:3])
    check("audit log records previews and refusals",
          {"preview", "refused"} <= {r.get("result") for r in records}
          and all("time" in r and "key" in r for r in records))
    check("audit log is private", os.path.isfile(log) and (os.stat(log).st_mode & 0o077) == 0)

    # Control characters are refused before preview and before every backend.
    def all_files():
        out = {}
        for folder, dirs, names in os.walk(home):
            for name in dirs:
                path = os.path.join(folder, name)
                out[os.path.relpath(path, home)] = "directory"
            for name in names:
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, home)
                if rel == os.path.relpath(log, home):
                    continue
                if os.path.islink(path):
                    out[rel] = ("link", os.readlink(path))
                else:
                    with open(path, "rb") as fh:
                        out[rel] = fh.read()
        return out

    def audit_lines():
        with open(log, "rb") as fh:
            return fh.read().splitlines()

    control_cases = []
    targets = (
        ("hyprland", "misc:font_family", "Sans"),
        ("bar", "bar/bar_height", "40"),
        ("clock", "datetime/date-style", "iso"),
        ("notifications", "notifications/popup-position", "top-left"),
        ("cursor", "cursor/theme", "SyntheticCursor"),
    )
    for index, (backend, key, good) in enumerate(targets):
        for label, char in (("LF", "\n"), ("CR", "\r"), ("TAB", "\t")):
            payload = good + char + "hidden-control-payload"
            preview = bool(index % 2)
            control_cases.append((f"{backend} {label}", key, payload, preview))

    for label, char in (("LF", "\n"), ("CR", "\r"), ("TAB", "\t")):
        payload = "4" + char + "hidden-control-payload"
        control_cases.extend((
            (f"hyprland list {label}", "decoration:shadow:offset", [payload, 3], False),
            (f"hyprland nested list {label}", "decoration:shadow:offset", [4, [payload]], True),
            (f"hyprland dict value {label}", "decoration:shadow:offset",
             {"x": [4, {"y": payload}]}, False),
            (f"hyprland dict key {label}", "decoration:shadow:offset",
             {payload: 4}, True),
        ))
    for label, char in (("NUL", "\x00"), ("US", "\x1f"), ("DEL", "\x7f")):
        control_cases.append((f"hyprland {label}", "misc:font_family", "Sans" + char, False))
    control_cases.append(("tiling key LF", "dwindle:force_split", "top\nvalue", False))

    invoked = []

    def forbidden_backend(*args, **kwargs):
        invoked.append(args)
        return 1, "", "backend must not be invoked"

    previous_run = adapters.run
    adapters.run = forbidden_backend
    writer.preview_backend = forbidden_backend
    writer.apply_backend = forbidden_backend
    try:
        for label, key, payload, preview in control_cases:
            before_all = all_files()
            before_audit = audit_lines()
            invoked.clear()
            res = writer.set_setting(key, payload, preview=preview, allow_advanced=True)
            after_all = all_files()
            after_audit = audit_lines()
            added = [json.loads(line) for line in after_audit[len(before_audit):]]
            audit_ok = (
                after_audit[:len(before_audit)] == before_audit
                and len(added) == 1
                and set(added[0]) == {"time", "key", "mode", "result", "error"}
                and added[0]["result"] == "refused"
                and added[0]["error"] == res.get("error")
                and "hidden-control-payload" not in json.dumps(added)
            )
            check(f"control character refused: {label} ({'preview' if preview else 'apply'})",
                  res == {"error": "value must not contain control characters (below U+0020 or U+007F)"}
                  and before_all == after_all and audit_ok and not invoked,
                  (res, invoked, added))
    finally:
        adapters.run = previous_run
        del writer.preview_backend
        del writer.apply_backend

    check("spaces, Unicode and literal backslash escapes are not control characters",
          not adapters.has_control_characters(["Sans Extra", {"\u00e9": "a\\nb", "value": 3}]))

    os.rename(log, log + ".saved")
    os.symlink(os.path.join(home, "elsewhere"), log)
    before = files(home)
    res = writer.set_setting("general:gaps_in", 12)
    check("unwritable audit log prevents the change", "error" in res and files(home) == before, res)
    os.unlink(log)
    os.rename(log + ".saved", log)

    try:
        import mcp
    except ImportError:
        print("skip python-mcp not found; settings MCP stdio write checks skipped")
    else:
        loader = importlib.machinery.SourceFileLoader(
            "read_test_700", os.path.join(ROOT, "core", "tests", "test-settings-mcp-700.py"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        env = os.environ.copy()
        mcp_root = os.path.dirname(os.path.dirname(os.path.abspath(mcp.__file__)))
        env["PYTHONPATH"] = mcp_root + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        client = module.Client(env, "--allow-writes")
        try:
            client.initialize()
            tools = [tool["name"] for tool in client.tools()["result"]["tools"]]
            check("--allow-writes lists set_setting and undo",
                  {"set_setting", "undo"} <= set(tools), tools)
            res = client.call("set_setting", {"key": "bar/bar_height", "value": 46})
            first_id = res.get("write_id")
            check("stdio set_setting applies by default",
                  bool(first_id) and res == {"old_value": 44, "new_value": 46, "type": "int",
                          "undo": 'set_setting(key="bar/bar_height", value=44)',
                          "write_id": first_id}, res)
            if "undo" in res:
                undone = client.call("set_setting", parse_undo(res["undo"]))
                check("stdio undo restores the value", undone.get("new_value") == 44, undone)
            res = client.call("set_setting", {
                "key": "bar/bar_height", "value": 46, "expect": 40})
            check("stdio set_setting refuses a stale expected value",
                  "error" in res and client.call("get_setting", {"key": "bar/bar_height"}).get("value") == 44,
                  res)
            res = client.call("set_setting", {
                "key": "bar/bar_height", "value": 46, "expect": 44})
            check("stdio set_setting applies when expected value matches",
                  res.get("new_value") == 46, res)
            res = client.call("set_setting", {
                "key": "bar/bar_height", "value": 44, "expect": 46})
            check("stdio conditional undo restores the value", res.get("new_value") == 44, res)
            writer = adapters.Writer()
            res = writer.set_setting("bar/bar_height", 46, expect=True)
            check("expected boolean is not coerced to a number", "error" in res, res)
            res = client.call("set_setting", {
                "key": "decoration:shadow:offset", "value": [2, 3], "preview": True})
            check("stdio preview accepts vec2", res.get("preview") is True, res)

            def read_records():
                with open(log, encoding="utf-8") as fh:
                    return [json.loads(line) for line in fh]

            def value(key):
                return client.call("get_setting", {"key": key}).get("value")

            bar_before = value("bar/bar_height")
            gap_before = value("general:gaps_in")
            second_gap = 14 if gap_before != 14 else 15
            with open(log, "rb") as fh:
                previous_log = fh.read()
            bar_write = client.call("set_setting", {"key": "bar/bar_height", "value": 48})
            gap_write = client.call("set_setting", {"key": "general:gaps_in", "value": second_gap})
            records = read_records()
            logged = [r for r in records if r.get("write_id") == bar_write.get("write_id")
                      and r.get("result") == "applied"]
            with open(log, "rb") as fh:
                current_log = fh.read()
            check("write is appended to the log with time, setting and values",
                  current_log.startswith(previous_log) and len(logged) == 1
                  and bool(logged[0].get("time")) and logged[0].get("key") == "bar/bar_height"
                  and logged[0].get("old_value") == bar_before
                  and logged[0].get("new_value") == 48 and logged[0].get("mode") == "apply",
                  logged)

            later = client.call("set_setting", {"key": "bar/bar_height", "value": 50})
            blocked = client.call("undo", {"write_id": bar_write.get("write_id")})
            check("undo refuses an earlier change while a later one remains",
                  "error" in blocked and value("bar/bar_height") == 50, blocked)
            reverted = client.call("undo", {})
            last_log = read_records()[-1]
            check("undo restores the last write and logs the undo",
                  reverted.get("undone") == later.get("write_id") and value("bar/bar_height") == 48
                  and last_log.get("mode") == "undo" and last_log.get("result") == "applied"
                  and last_log.get("undo_of") == later.get("write_id")
                  and last_log.get("old_value") == 50 and last_log.get("new_value") == 48
                  and last_log.get("key") == "bar/bar_height" and bool(last_log.get("time")),
                  (reverted, last_log))
            specific = client.call("undo", {"write_id": bar_write.get("write_id")})
            check("undo by write id restores that change only",
                  specific.get("undone") == bar_write.get("write_id")
                  and value("bar/bar_height") == bar_before and value("general:gaps_in") == second_gap
                  and read_records()[-1].get("undo_of") == bar_write.get("write_id"), specific)
            repeated = client.call("undo", {"write_id": bar_write.get("write_id")})
            check("undo refuses to repeat the same change", "error" in repeated, repeated)
            unknown = client.call("undo", {"write_id": "missing"})
            check("undo refuses an unknown write id", "error" in unknown, unknown)
        finally:
            client.close()

        # A restarted server can still undo the change from the saved log.
        writer = adapters.Writer()
        restored = writer.undo()
        check("a new server undoes the remaining change from the log",
              restored.get("undone") == gap_write.get("write_id")
              and restored.get("new_value") == gap_before, restored)

        changed = writer.set_setting("bar/bar_height", 48)
        entry = writer.registry.resolve("bar/bar_height")
        backend, target = writer.classify(entry)
        writer.apply_backend(backend, target, 52)
        stale = writer.undo(changed.get("write_id"))
        check("undo refuses to overwrite a setting changed elsewhere",
              "error" in stale and writer.current(entry) == 52, stale)
        writer.apply_backend(backend, target, 48)
        restored = writer.undo(changed.get("write_id"))
        check("undo succeeds once the recorded value is present",
              restored.get("new_value") == bar_before, restored)

    # Cursor trails (#568): writes keep the full configuration for undo.
    writer = adapters.Writer()
    trail_path = os.path.join(home, ".config", "demiarch", "cursor-trails.json")
    trail_keys = [
        "cursor/trails-enabled", "cursor/trails-preset", "cursor/trails-size",
        "cursor/trails-amount", "cursor/trails-fade",
    ]

    def trail_saved():
        if not os.path.exists(trail_path):
            return None
        with open(trail_path, "rb") as fh:
            return fh.read()

    def trail_values():
        return [writer.current(writer.registry.resolve(key)) for key in trail_keys]

    def trail_audit():
        with open(log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    check("cursor trails MCP reads defaults without writing",
          trail_values() == [False, "builtin:ribbon", 9, 360, 330] and trail_saved() is None,
          trail_values())
    search = writer.registry.search
    found = {entry["id"] for entry in search.search(writer.registry.index, "cursor trail")}
    check("cursor trail controls are in settings search", set(trail_keys) <= found, found)

    # Run first in a separate process so a lock conflict fails instead of hanging the suite.
    with tempfile.TemporaryDirectory(prefix="demiarch-mcp-trails-") as trail_home:
        code = (
            "import json, sys; sys.path.insert(0, sys.argv[1]); "
            "import settings_adapters as a; w = a.Writer(); "
            "r = w.set_setting('cursor/trails-enabled', True); "
            "e = w.registry.resolve('cursor/trails-enabled'); "
            "enabled = w.current(e); "
            "u = w.undo(r['write_id']) if 'write_id' in r else {}; "
            "print(json.dumps([r, enabled, u, w.current(e)]))"
        )
        try:
            child = subprocess.run(
                [sys.executable, "-B", "-c", code, HYPR], env=isolated_env(trail_home),
                capture_output=True, text=True, timeout=20)
            values = json.loads(child.stdout) if child.returncode == 0 else child.stderr
            ok = (isinstance(values, list) and "error" not in values[0]
                  and values[1] is True and "undone" in values[2] and values[3] is False)
        except (subprocess.TimeoutExpired, ValueError) as err:
            ok, values = False, repr(err)
        check("MCP write enabling cursor trails and its undo complete within a timeout", ok, values)

    preview_result = writer.set_setting("cursor/trails-enabled", True, preview=True)
    check("cursor trails MCP preview does not write settings",
          preview_result.get("preview") is True and trail_saved() is None, preview_result)
    invalid = [
        writer.set_setting("cursor/trails-enabled", "yes"),
        writer.set_setting("cursor/trails-size", 33),
        writer.set_setting("cursor/trails-size", True),
        writer.set_setting("cursor/trails-preset", "missing"),
        writer.set_setting("cursor/trails-preset", "--json"),
        writer.set_setting("cursor/trails-fade", 50),
    ]
    check("cursor trails MCP rejects invalid values without writing",
          all("error" in result for result in invalid) and trail_saved() is None, invalid)

    initial = writer.set_setting("cursor/trails-enabled", True)
    initial_saved = trail_saved()
    initial_undo = writer.undo(initial.get("write_id")) if initial.get("write_id") else {}
    check("undoing the first cursor trail change removes the created settings file",
          initial_saved is not None and "error" not in initial_undo and trail_saved() is None,
          (initial, initial_undo))

    for key, value in (
        ("cursor/trails-size", 12),
        ("cursor/trails-amount", 240),
        ("cursor/trails-fade", 800),
    ):
        result = writer.set_setting(key, value)
        check(f"cursor trails MCP writes {key}", "error" not in result
              and writer.current(writer.registry.resolve(key)) == value, result)
    before_preset = trail_saved()
    changed = writer.set_setting("cursor/trails-preset", "builtin:particles")
    after_preset = json.loads(trail_saved())
    logged = [r for r in trail_audit() if r.get("write_id") == changed.get("write_id")
              and r.get("result") == "applied"]
    check("cursor trails MCP changes preset and logs the full previous configuration",
          after_preset["preset"] == "builtin:particles"
          and "amount" not in after_preset["overrides"]
          and bool(logged) and logged[-1].get("old_config", {}).get("settings") == json.loads(before_preset),
          (changed, after_preset, logged))
    undone = adapters.Writer().undo(changed.get("write_id"))
    check("undoing a cursor trail preset restores the full previous configuration",
          "error" not in undone and trail_saved() == before_preset
          and writer.current(writer.registry.resolve("cursor/trails-preset")) == "builtin:ribbon",
          (undone, trail_saved()))

    changed = writer.set_setting("cursor/trails-preset", "builtin:tether")
    ct = adapters.trails_module()
    ct.change_settings(ct.parser().parse_args(["config", "amount", "300"]))
    external = trail_saved()
    refused = writer.undo(changed.get("write_id"))
    check("cursor trails undo refuses to overwrite later external changes",
          "error" in refused and trail_saved() == external, refused)

    size_write = writer.set_setting("cursor/trails-size", 7)
    preset_write = writer.set_setting("cursor/trails-preset", "builtin:ribbon")
    refused = writer.undo(size_write.get("write_id"))
    check("cursor trails undo requires later related changes to be undone first",
          "error" in refused and "later change" in refused["error"], refused)
    writer.undo(preset_write.get("write_id"))
    writer.undo(size_write.get("write_id"))

    try:
        import mcp as trails_mcp
    except ImportError:
        print("skip python-mcp not found; cursor trails MCP stdio checks skipped")
    else:
        loader = importlib.machinery.SourceFileLoader(
            "read_trails_test", os.path.join(ROOT, "core", "tests", "test-settings-mcp-700.py"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        env = os.environ.copy()
        env["PYTHONPATH"] = os.path.dirname(os.path.dirname(os.path.abspath(trails_mcp.__file__))) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        readonly = module.Client(env)
        try:
            readonly.initialize()
            before = trail_saved()
            audit_before = trail_audit()
            value = readonly.call("get_setting", {"key": "cursor/trails-preset"})
            readonly.send({"jsonrpc": "2.0", "id": readonly.next_id, "method": "tools/call",
                           "params": {"name": "set_setting",
                                      "arguments": {"key": "cursor/trails-enabled", "value": True}}})
            reply = readonly.recv()
            check("default MCP server reads cursor trails and refuses to write them",
                  value.get("value") == json.loads(before)["preset"]
                  and ("error" in reply or reply.get("result", {}).get("isError") is True)
                  and trail_saved() == before and trail_audit() == audit_before,
                  (value, reply))
        finally:
            readonly.close()
        writable = module.Client(env, "--allow-writes")
        try:
            writable.initialize()
            ct.change_settings(ct.parser().parse_args(["config", "amount", "300"]))
            before = trail_saved()
            changed = writable.call("set_setting", {"key": "cursor/trails-preset",
                                                    "value": "builtin:particles"})
            after = trail_saved()
            restored = writable.call("undo", {"write_id": changed.get("write_id", "missing")})
            check("MCP with --allow-writes changes cursor trails and fully undoes the preset",
                  "error" not in changed and after != before and "error" not in restored
                  and trail_saved() == before, (changed, restored))
        finally:
            writable.close()

    print(f"Passed: {passed}, Failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    if os.environ.get("DEMIARCH_MCP_WRITE_TEST") == "1":
        sys.exit(main())
    folder = tempfile.mkdtemp(prefix="demiarch-mcp-write-")
    try:
        environment = isolated_env(folder)
        environment["DEMIARCH_MCP_WRITE_TEST"] = "1"
        try:
            import mcp as installed_mcp
        except ImportError:
            pass
        else:
            root = os.path.dirname(os.path.dirname(os.path.abspath(installed_mcp.__file__)))
            environment["PYTHONPATH"] = root + (
                os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else "")
        code = subprocess.run([sys.executable, os.path.abspath(__file__)], env=environment).returncode
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    sys.exit(code)
