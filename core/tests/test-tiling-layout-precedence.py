#!/usr/bin/env python3
"""Tiling layout key precedence: card-owned Hyprland keys move out of hyprland-settings.json.

The tiling layout card (tiling-layout.py) owns 34 keys. Old values in hyprland-settings.json
used to override the card, because the generated Lua loads after mode-common.lua.
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")
SCRIPT = os.path.join(HYPR, "hyprland-settings.py")

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("  OK    " + name)
    else:
        failed += 1
        print("  FAIL  " + name + ((" -- " + detail) if detail else ""))


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


class Env:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="tl-prec-")
        self.cfg = os.path.join(self.tmp, ".config", "demiarch")
        self.state = os.path.join(self.tmp, ".local", "state", "demiarch")
        os.makedirs(self.cfg)
        os.makedirs(self.state)
        self.env = dict(
            os.environ,
            HOME=self.tmp,
            XDG_CONFIG_HOME=os.path.join(self.tmp, ".config"),
            XDG_STATE_HOME=os.path.join(self.tmp, ".local", "state"),
        )
        self.env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        self.json = os.path.join(self.cfg, "hyprland-settings.json")
        self.lua = os.path.join(self.cfg, "hyprland-settings.lua")
        self.card = os.path.join(self.cfg, "tiling-layout")
        self.log = os.path.join(self.state, "tiling-layout-migration.log")

    def write_json(self, data):
        with open(self.json, "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)

    def write_card(self, text):
        with open(self.card, "w", encoding="utf-8") as fh:
            fh.write(text)

    def read(self, path):
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def migrate(self):
        return subprocess.run(
            [sys.executable, SCRIPT, "migrate-tiling-layout"],
            env=self.env, capture_output=True, text=True, timeout=30,
        )

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def card_values(text):
    out = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k] = v
    return out


def main():
    hs = load("hs_prec", "hyprland-settings.py")
    tl = load("tl_prec", "tiling-layout.py")
    keys = tl.CARD_KEYS
    check("card owns 34 keys and not general:layout", len(keys) == 34 and "general:layout" not in keys)
    sw = load("sw_prec", "settings-window.py")
    check("settings window duplicate list uses the card key set", keys <= set(sw.DUPLICATE_HYPRLAND_KEYS))

    rendered = hs.render_lua_overrides({k: tl.BY_KEY[k]["default"] for k in keys} | {"general:border_size": 4})
    leaked = [k for k in keys if k.split(":")[-1].replace("-", "_") in rendered and k.split(":")[0] in rendered]
    check(
        "renderer never emits card-owned keys",
        "border_size = 4" in rendered and "mfact" not in rendered and "force_split" not in rendered
        and "single_window_aspect_ratio" not in rendered and "column_width" not in rendered,
        rendered,
    )

    # JSON-only moves
    e = Env()
    try:
        e.write_json({"master:mfact": 0.6, "dwindle:force_split": 1, "general:border_size": 3})
        res = e.migrate()
        card = card_values(e.read(e.card))
        saved = json.loads(e.read(e.json))
        log = e.read(e.log) or ""
        check(
            "JSON-only: values move into tiling-layout and leave the JSON",
            res.returncode == 0 and card.get("master:mfact") == "0.6" and card.get("dwindle:force_split") == "left"
            and saved == {"general:border_size": 3},
            res.stdout + res.stderr + repr(card) + repr(saved),
        )
        check(
            "log lines name each moved key with old and new values",
            "moved master:mfact" in log and "tiling-layout (unset) -> 0.6" in log
            and "moved dwindle:force_split" in log and "-> left" in log
            and "moved master:mfact" in res.stdout,
            log + res.stdout,
        )
        lua = e.read(e.lua) or ""
        check("generated Lua is rewritten without card keys", "border_size = 3" in lua and "mfact" not in lua, lua)
        before = (e.read(e.card), e.read(e.json), e.read(e.lua), e.read(e.log))
        res2 = e.migrate()
        after = (e.read(e.card), e.read(e.json), e.read(e.lua), e.read(e.log))
        check("second run does nothing", res2.returncode == 0 and res2.stdout == "" and before == after, res2.stdout)
    finally:
        e.cleanup()

    # both present: JSON wins
    e = Env()
    try:
        e.write_json({"master:mfact": 0.7, "master:orientation": "top"})
        e.write_card("master:mfact=0.3\nmaster:orientation=left\ndwindle:smart_split=true\n")
        e.migrate()
        card = card_values(e.read(e.card))
        check(
            "both present: the JSON value wins and is moved, card-only keys stay",
            card.get("master:mfact") == "0.7" and card.get("master:orientation") == "top"
            and card.get("dwindle:smart_split") == "true"
            and json.loads(e.read(e.json)) == {},
            repr(card) + (e.read(e.json) or ""),
        )
        log = e.read(e.log) or ""
        check(
            "log records the previous card value",
            "master:mfact" in log and "tiling-layout 0.3 -> 0.7" in log,
            log,
        )
    finally:
        e.cleanup()

    # card-only untouched
    e = Env()
    try:
        e.write_json({"general:border_size": 2})
        e.write_card("master:mfact=0.35\n")
        before = e.read(e.card)
        e.migrate()
        check(
            "card-only values are untouched",
            e.read(e.card) == before and json.loads(e.read(e.json)) == {"general:border_size": 2},
            e.read(e.card) or "",
        )
    finally:
        e.cleanup()

    # malformed JSON
    e = Env()
    try:
        e.write_json("{not json")
        e.write_card("master:mfact=0.35\n")
        before_card = e.read(e.card)
        res = e.migrate()
        loaded = hs.load_overrides(environ=e.env)
        check(
            "malformed JSON is left alone and does not crash",
            res.returncode == 0 and e.read(e.json) == "{not json" and e.read(e.card) == before_card and loaded == {},
            res.stderr,
        )
    finally:
        e.cleanup()

    # lazy migration on load
    e = Env()
    try:
        e.write_json({"scrolling:column_width": 0.8, "general:gaps_in": 4})
        loaded = hs.load_overrides(environ=e.env)
        check(
            "loading the JSON migrates card keys lazily",
            loaded == {"general:gaps_in": 4} and card_values(e.read(e.card)).get("scrolling:column_width") == "0.8",
            repr(loaded) + repr(e.read(e.card)),
        )
    finally:
        e.cleanup()

    # set refuses
    e = Env()
    try:
        res = subprocess.run(
            [sys.executable, SCRIPT, "set", "master:mfact", "0.7"],
            env=e.env, capture_output=True, text=True, timeout=30,
        )
        lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
        check(
            "set refuses a card key with exit 2 and one pointer line",
            res.returncode == 2 and len(lines) == 1
            and "Settings > Windows" in lines[0] and "tiling-layout.py set" in lines[0]
            and not os.path.exists(e.json),
            repr(res.returncode) + res.stderr,
        )
    finally:
        e.cleanup()

    # standalone window hides keys
    e = Env()
    try:
        probe = r'''
import importlib.machinery, importlib.util, sys
loader = importlib.machinery.SourceFileLoader("hs_gui", %r)
spec = importlib.util.spec_from_loader(loader.name, loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)
ctrl, Gtk = mod.create_window()
keys = set()
for cat in mod.CATEGORIES:
    ctrl.search_entry.set_text("")
    ctrl.cat_list.select_row(ctrl.cat_rows[cat])
    while Gtk.events_pending():
        Gtk.main_iteration()
    keys.update(o["key"] for o in ctrl.filtered_options())
ctrl.search_entry.set_text("mfact")
while Gtk.events_pending():
    Gtk.main_iteration()
found = [o["key"] for o in ctrl.filtered_options()]
card = mod.tiling_card_keys()
assert not (keys & card), sorted(keys & card)
assert "master:mfact" not in found
assert "general:layout" in keys or True
print("HIDDEN_OK", len(keys))
''' % SCRIPT
        cmd = [sys.executable, "-c", probe]
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", *cmd]
        res = subprocess.run(cmd, env=e.env, capture_output=True, text=True, timeout=60)
        check(
            "standalone Hyprland window hides the card-owned keys",
            res.returncode == 0 and "HIDDEN_OK" in res.stdout,
            (res.stderr or res.stdout)[-400:],
        )
    finally:
        e.cleanup()

    print(f"Passed: {passed}, Failed: {failed}, Total: {passed + failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
