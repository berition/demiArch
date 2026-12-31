#!/usr/bin/env python3
"""Brave Origin defaults that follow demiArch until changed (#593).

Offline: uses temporary profiles and defaults, never a real Brave Origin profile.

  core/tests/test-brave-origin-defaults-593.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
HELPER = os.path.join(HERE, "..", "desktops", "shared", "brave", "brave_defaults.py")
SHIPPED = os.path.join(HERE, "..", "desktops", "shared", "brave", "defaults.json")

passed = failed = 0


def check(name, ok):
    global passed, failed
    print(("ok   " if ok else "FAIL ") + name)
    if ok:
        passed += 1
    else:
        failed += 1


class Env:
    def __init__(self, work):
        self.work = work
        self.prefs = os.path.join(work, "profile", "Default", "Preferences")
        self.state = os.path.join(work, ".local", "state")
        self.defaults = os.path.join(work, "defaults.json")
        self.write_defaults({
            "brave.tabs.vertical_tabs_on_right": {"value": True, "upstream": False},
            "brave.tabs.always_hide_tab_close_button": {"value": True, "upstream": False},
            "browser.show_forward_button": {"value": False, "upstream": True},
        })

    def write_defaults(self, prefs, policies=None):
        with open(self.defaults, "w") as f:
            json.dump({"preferences": prefs, "recommended_policies": policies or {}}, f)

    def write_prefs(self, data):
        os.makedirs(os.path.dirname(self.prefs), exist_ok=True)
        with open(self.prefs, "w") as f:
            json.dump(data, f)

    def read_prefs(self):
        with open(self.prefs) as f:
            return json.load(f)

    def run(self, *args, running="0"):
        env = dict(os.environ, HOME=self.work, XDG_STATE_HOME=self.state,
                   DEMIARCH_BRAVE_PREFERENCES=self.prefs,
                   DEMIARCH_BRAVE_DEFAULTS=self.defaults,
                   DEMIARCH_BRAVE_RUNNING=running)
        env.pop("XDG_CONFIG_HOME", None)
        return subprocess.run([sys.executable, HELPER, *args], env=env,
                              capture_output=True, text=True)


def get(tree, dotted):
    for part in dotted.split("."):
        if not isinstance(tree, dict) or part not in tree:
            return None
        tree = tree[part]
    return tree


def test_setup():
    # The install and update setup writes system defaults into a fake root.
    with tempfile.TemporaryDirectory() as work:
        dest = os.path.join(work, "root")
        home = os.path.join(work, "home")
        os.makedirs(os.path.join(dest, "opt", "brave-origin-bin"))
        os.makedirs(home)
        core = os.path.realpath(os.path.join(HERE, ".."))
        with open(os.path.join(core, "lib", "desktop.sh")) as f:
            source = f.read()
        names = ["managed_same", "managed_file", "managed_text", "config_user",
                 "config_home", "desktop_as_user", "browser_brave_origin_defaults",
                 "browser_brave_origin_setup"]
        functions = {}
        for name in names:
            match = re.search("^" + name + r"\(\) \{\n.*?^\}\n", source, re.M | re.S)
            assert match, name
            functions[name] = match.group(0)
        check("Brave Origin setup calls the defaults step",
              "\n  browser_brave_origin_defaults\n" in functions.pop("browser_brave_origin_setup"))
        script = os.path.join(work, "setup.sh")
        with open(script, "w") as f:
            f.write("""set -euo pipefail
MANAGED_SAME=0 MANAGED_CHANGED=0 MANAGED_BACKED_UP=0
as_root() { "$@"; }
managed_backup() { mv -f "$1" "$1.backup"; }
warn() { echo "warning: $*" >&2; }
die() { echo "$*" >&2; exit 1; }
""")
            f.write("".join(functions.values()))
            f.write("browser_brave_origin_defaults\n")
        user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        env = dict(os.environ, HOME=home, USER=user, DEMIARCH_USER=user,
                   DEMIARCH_ROOT=core, DEMIARCH_DESTDIR=dest, DEMIARCH_BRAVE_RUNNING="0",
                   XDG_CONFIG_HOME=os.path.join(home, ".config"))
        for k in ("DEMIARCH_DRY_RUN", "DEMIARCH_BRAVE_DEFAULTS", "DEMIARCH_BRAVE_PREFERENCES"):
            env.pop(k, None)
        policy = os.path.join(dest, "etc", "brave", "policies", "recommended", "demiarch.json")
        initial = os.path.join(dest, "opt", "brave-origin-bin", "initial_preferences")
        with open(SHIPPED) as f:
            shipped = json.load(f)

        def setup():
            r = subprocess.run(["bash", script], env=env, capture_output=True, text=True)
            if r.returncode != 0 or "warning:" in r.stderr:
                print(r.stdout, r.stderr)
            return r

        r = setup()
        ok = r.returncode == 0 and os.path.isfile(policy) and os.path.isfile(initial)
        check("setup writes the recommended policies",
              ok and json.load(open(policy)) == shipped["recommended_policies"])
        expected = {}
        for key, entry in shipped["preferences"].items():
            node = expected
            parts = key.split(".")
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = entry["value"]
        check("setup writes initial_preferences for a new profile",
              ok and json.load(open(initial)) == expected
              and not os.path.exists(os.path.join(home, ".config", "BraveSoftware")))

        prefs = os.path.join(home, ".config", "BraveSoftware", "Brave-Origin", "Default", "Preferences")
        os.makedirs(os.path.dirname(prefs))
        with open(prefs, "w") as f:
            json.dump({"browser": {"show_forward_button": "custom"}}, f)
        # An existing profile from before demiArch shipped these defaults.
        os.unlink(os.path.join(home, ".local", "state", "demiarch", "brave-defaults.json"))
        r = setup()
        with open(prefs) as f:
            data = json.load(f)
        check("setup merges defaults into an existing profile",
              r.returncode == 0 and get(data, "brave.tabs.vertical_tabs_on_right") is True
              and get(data, "browser.show_forward_button") == "custom")


def main():
    with tempfile.TemporaryDirectory() as work:
        e = Env(work)
        # First apply on an existing profile: unset and upstream-default keys get the
        # demiArch default; a key the user changed is kept.
        e.write_prefs({"brave": {"tabs": {"vertical_tabs_on_right": False,
                                          "always_hide_tab_close_button": False}},
                       "browser": {"show_forward_button": True},
                       "other": {"keep": 1}})
        r = e.run("apply")
        p = e.read_prefs()
        check("an unset or upstream-default key gets the demiArch default",
              r.returncode == 0
              and get(p, "brave.tabs.vertical_tabs_on_right") is True
              and get(p, "brave.tabs.always_hide_tab_close_button") is True
              and get(p, "browser.show_forward_button") is False
              and get(p, "other.keep") == 1)
        shipped = os.path.join(e.state, "demiarch", "brave-defaults.json")
        log = os.path.join(e.state, "demiarch", "brave-defaults.log")
        check("the shipped values are recorded",
              os.path.exists(shipped)
              and json.load(open(shipped))["preferences"]["brave.tabs.vertical_tabs_on_right"] is True)
        check("the last merge is logged on one line",
              os.path.exists(log) and len(open(log).read().strip().splitlines()) == 1)

        # The user changes one key; a new release changes two defaults.
        p["brave"]["tabs"]["vertical_tabs_on_right"] = False
        e.write_prefs(p)
        e.write_defaults({
            "brave.tabs.vertical_tabs_on_right": {"value": True, "upstream": False},
            "brave.tabs.always_hide_tab_close_button": {"value": False, "upstream": False},
            "browser.show_forward_button": {"value": True, "upstream": True},
        })
        e.run("apply")
        p = e.read_prefs()
        check("an untouched key follows the new default",
              get(p, "brave.tabs.always_hide_tab_close_button") is False
              and get(p, "browser.show_forward_button") is True)
        check("a changed key is kept, even when set back to Brave's own default",
              get(p, "brave.tabs.vertical_tabs_on_right") is False)

        # A key removed from the shipped defaults is left as it is.
        e.write_defaults({
            "brave.tabs.vertical_tabs_on_right": {"value": True, "upstream": False},
        })
        before = e.read_prefs()
        e.run("apply")
        check("a key removed upstream is left as is", e.read_prefs() == before)

        # Nothing is written while Brave is running.
        e.write_defaults({
            "brave.tabs.vertical_tabs_on_right": {"value": True, "upstream": False},
            "browser.show_forward_button": {"value": False, "upstream": True},
        })
        p = e.read_prefs()
        p["browser"]["show_forward_button"] = True
        e.write_prefs(p)
        before = open(e.prefs).read()
        r = e.run("apply", running="1")
        check("nothing is written while Brave is running",
              r.returncode == 0 and open(e.prefs).read() == before
              and "running" in r.stdout)

        # Dry run changes nothing.
        r = e.run("apply", "--dry-run")
        check("apply --dry-run changes nothing",
              r.returncode == 0 and open(e.prefs).read() == before and "would set" in r.stdout)

        # While Brave is running, a check that needs no preference change writes nothing either.
        snap = [open(f).read() for f in (e.prefs, shipped, log)]
        saved_defaults = open(e.defaults).read()
        e.write_defaults({
            "brave.tabs.vertical_tabs_on_right": {"value": True, "upstream": False},
        })
        r = e.run("apply", running="1")
        check("running Brave leaves preferences, state and log untouched",
              r.returncode == 0 and [open(f).read() for f in (e.prefs, shipped, log)] == snap)
        with open(e.defaults, "w") as f:
            f.write(saved_defaults)

        # Status names the changed key.
        r = e.run("status")
        check("status shows a key changed by the user",
              "brave.tabs.vertical_tabs_on_right: changed by user" in r.stdout)
        r = e.run("status", "--json")
        try:
            data = json.loads(r.stdout)
            states = {row["key"]: row["state"] for row in data["settings"]}
        except ValueError:
            states = {}
        check("status --json is JSON", states.get("brave.tabs.vertical_tabs_on_right") == "changed by user")

    with tempfile.TemporaryDirectory() as work:
        e = Env(work)
        r = e.run("apply")
        check("a missing profile is left for initial_preferences",
              r.returncode == 0 and not os.path.exists(e.prefs) and "new profile" in r.stdout.lower())
        # Brave seeds the profile later. The user changes one seeded setting.
        seeded = json.loads(e.run("initial").stdout)
        seeded["brave"]["tabs"]["vertical_tabs_on_right"] = False
        seeded["brave"]["location_bar_is_wide"] = False
        e.write_prefs(seeded)
        e.write_defaults({
            "brave.tabs.vertical_tabs_on_right": {"value": True, "upstream": False},
            "brave.tabs.always_hide_tab_close_button": {"value": True, "upstream": False},
            "browser.show_forward_button": {"value": True, "upstream": True},
            "brave.location_bar_is_wide": {"value": True, "upstream": False},
        })
        e.run("apply")
        p = e.read_prefs()
        check("a seeded profile follows later defaults and keeps the user's changes",
              get(p, "brave.tabs.vertical_tabs_on_right") is False
              and get(p, "browser.show_forward_button") is True
              and get(p, "brave.location_bar_is_wide") is True)

    with tempfile.TemporaryDirectory() as work:
        e = Env(work)
        e.write_prefs({"brave": {"tabs": {"vertical_tabs_on_right": "custom"}}})
        e.run("apply")
        p = e.read_prefs()
        check("the first merge keeps a setting the user already changed",
              get(p, "brave.tabs.vertical_tabs_on_right") == "custom")
        del p["brave"]["tabs"]["always_hide_tab_close_button"]
        e.write_prefs(p)
        e.run("apply")
        check("after the first merge a setting the user removed stays removed",
              get(e.read_prefs(), "brave.tabs.always_hide_tab_close_button") is None)

    test_setup()

    # The shipped file itself.
    data = json.load(open(SHIPPED))
    prefs = data["preferences"]
    check("shipped defaults put vertical tabs on the right and hide tab close buttons",
          prefs["brave.tabs.vertical_tabs_on_right"]["value"] is True
          and prefs["brave.tabs.always_hide_tab_close_button"]["value"] is True)
    banned = ("homepage", "history", "password", "sync", "account", "extensions")
    values = [v for entry in prefs.values() for v in entry.values()]
    values += list(data["recommended_policies"].values())
    check("shipped defaults carry no history, login, sync or account data",
          not any(b in k for k in prefs for b in banned)
          and all(isinstance(v, bool) for v in values))
    r = subprocess.run([sys.executable, HELPER, "initial"], capture_output=True, text=True)
    init = json.loads(r.stdout)
    check("initial_preferences nests the shipped defaults",
          get(init, "brave.tabs.vertical_tabs_on_right") is True)
    r = subprocess.run([sys.executable, HELPER, "policies"], capture_output=True, text=True)
    check("policies output is a JSON object", isinstance(json.loads(r.stdout), dict))

    print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
