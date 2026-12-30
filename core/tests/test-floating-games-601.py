#!/usr/bin/env python3
"""Games float by default in every desktop mode (#601).

Loads rules.lua under Lua with a mocked Hyprland and fake /proc data, then switches modes
with core/tools/mode and a mock hyprctl. No Hyprland or display needed.

  core/tests/test-floating-games-601.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
CORE = Path(__file__).resolve().parent.parent
HYPR = CORE / "desktops" / "shared" / "hypr"

LUA = r'''
local rules_path, floating_default, scenario = arg[1], arg[2] == "floating", arg[3]
local rules, events, windows, reads = {}, {}, {}, 0
local procs = {}

local function find(selector)
  for _, w in ipairs(windows) do
    if selector == "address:" .. w.address then return w end
  end
  error("dispatch targeted an unknown window: " .. tostring(selector))
end

hl = {
  window_rule = function(r) rules[#rules + 1] = r end,
  layer_rule = function() end,
  on = function(name, fn)
    events[name] = events[name] or {}
    table.insert(events[name], fn)
  end,
  get_windows = function() return windows end,
  dsp = { window = {
    tag = function(a) a.kind = "tag"; return a end,
    float = function(a) a.kind = "float"; return a end,
  } },
  dispatch = function(a)
    local w = find(a.window)
    if a.kind == "tag" then
      assert(a.tag == "+game")
      w.tags[#w.tags + 1] = "game"
      -- Tagging an open window only reapplies dynamic effects, never the static float rule.
    elseif a.kind == "float" then
      assert(a.action == "enable", tostring(a.action))
      w.floating = true
    end
  end,
}

local real_open = io.open
io.open = function(path, mode)
  local pid, kind = tostring(path):match("^/proc/(%d+)/(%a+)$")
  if pid then
    reads = reads + 1
    local p = procs[tonumber(pid)]
    if not p then return nil end
    local data = p[kind]
    if not data then return nil end
    return { read = function() return data end, close = function() end }
  end
  return real_open(path, mode)
end

dofile(rules_path)

local function tagged(w, name)
  for _, t in ipairs(w.tags) do
    if t == name or t == name .. "*" then return true end
  end
  return false
end

local function matches(r, w)
  for k, v in pairs(r.match or {}) do
    if k == "class" then
      -- Convert the simple anchored regular expressions used by these rules to Lua patterns.
      local function lua_pattern(alt)
        local out, i = {}, 1
        while i <= #alt do
          local c = alt:sub(i, i)
          if c == "\\" then out[#out + 1] = "%" .. alt:sub(i + 1, i + 1); i = i + 2
          elseif alt:sub(i, i + 1) == ".*" then out[#out + 1] = ".*"; i = i + 2
          else
            if c:match("[%^%$%(%)%%%.%[%]%*%+%-%?]") then out[#out + 1] = "%" .. c else out[#out + 1] = c end
            i = i + 1
          end
        end
        return "^" .. table.concat(out) .. "$"
      end
      local body = v:gsub("^%^", ""):gsub("%$$", "")
      if body:sub(1, 1) == "(" and body:sub(-1) == ")" then body = body:sub(2, -2) end
      local ok = false
      for alt in body:gmatch("[^|]+") do
        if w.class:match(lua_pattern(alt)) then ok = true end
      end
      if not ok then return false end
    elseif k == "tag" then
      if not tagged(w, v) then return false end
    elseif k == "content" then
      if w.content_type ~= v then return false end
    elseif k == "xwayland" then
      if w.xwayland ~= v then return false end
    elseif k == "modal" then
      return false
    else
      return false
    end
  end
  return true
end

local next_id = 0
local function window(class, opts)
  opts = opts or {}
  next_id = next_id + 1
  local w = {
    address = string.format("0x%x", 255 + next_id), class = class, initial_class = opts.initial or class,
    title = opts.title or "Window", tags = {}, content_type = opts.content or "none",
    xwayland = true, floating = floating_default, pid = opts.pid or (1000 + next_id), fullscreen = 0,
  }
  if opts.exe then
    local env = ""
    for k, v in pairs(opts.env or {}) do env = env .. k .. "=" .. v .. "\0" end
    procs[w.pid] = { cmdline = opts.exe .. "\0", environ = env }
  end
  windows[#windows + 1] = w
  return w
end

local function emit(name, w)
  for _, fn in ipairs(events[name] or {}) do fn(w) end
end

local function apply_rules(w)
  for _, r in ipairs(rules) do
    if matches(r, w) then
      if r.tag and r.tag:sub(1, 1) == "+" then w.tags[#w.tags + 1] = r.tag:sub(2) .. "*" end
      if r.float ~= nil then w.floating = r.float end
      if r.tile ~= nil then w.floating = not r.tile end
      if r.fullscreen then w.fullscreen = 2 end
    end
  end
end

local function open(class, opts)
  local w = window(class, opts)
  apply_rules(w)
  emit("window.open", w)
  return w
end

local passed = 0
local function check(name, cond)
  if not cond then
    io.stderr:write("FAIL " .. name .. "\n")
    os.exit(1)
  end
  passed = passed + 1
end

local function game(name, w)
  check(name .. " is tagged as a game", tagged(w, "game"))
  check(name .. " floats", w.floating == true)
end

local function other(name, w)
  check(name .. " is not tagged as a game", not tagged(w, "game"))
  check(name .. " follows the desktop mode", w.floating == floating_default)
end

if scenario == "open" then
  for _, r in ipairs(rules) do
    if r.name == "games" then check("shared game rule floats games", r.float == true) end
  end
  local steam = open("steam_app_730")
  game("Steam game", steam)
  check("Steam game keeps its own size and is not forced fullscreen", steam.fullscreen == 0)
  game("Proton game", open("steam_app_1245620", { exe = "C:\\game.exe" }))
  game("Proton without app id", open("steam_proton"))
  game("gamescope", open("gamescope"))
  game("Minecraft", open("Minecraft* 1.21"))
  game("content game", open("native-game", { content = "game" }))
  game("non-Steam Proton", open("nonsteam.exe", { exe = "C:\\NonSteam\\game.exe",
    env = { STEAM_COMPAT_DATA_PATH = "/home/u/prefix" } }))
  game("umu", open("umu.exe", { exe = "C:\\u\\u.exe", env = { UMU_ID = "umu-default" } }))
  game("Lutris Wine", open("lutrisgame.exe", { exe = "C:\\l\\g.exe", env = { LUTRIS_GAME_UUID = "abc" } }))
  game("Heroic Wine", open("heroicgame.exe", { exe = "C:\\h\\g.exe", env = { HEROIC_APP_NAME = "abc" } }))
  game("Steam-launched Wine", open("winegame.exe", { exe = "C:\\s\\g.exe", env = { SteamAppId = "123" } }))
  game("standalone Wine game", open("standalone.exe", { exe = "C:\\GOG Games\\Standalone\\standalone.exe" }))

  other("Steam client", open("steam", { exe = "/usr/bin/steam", env = { SteamAppId = "123", LUTRIS_GAME_UUID = "x" } }))
  other("Steam web helper", open("steamwebhelper", { env = {} }))
  other("Wine editor", open("notepad++.exe", { exe = "C:\\Program Files\\Notepad++\\notepad++.exe",
    env = { WINEPREFIX = "/home/u/.wine", SteamAppId = "0" } }))
  other("Wine configuration", open("winecfg.exe", { exe = "C:\\windows\\winecfg.exe",
    env = { STEAM_COMPAT_DATA_PATH = "/home/u/prefix" } }))
  local before = reads
  other("terminal", open("com.mitchellh.ghostty"))
  check("ordinary native windows do not read process data", reads == before)
else
  local w = open("late.exe", { exe = "C:\\late\\late.exe", env = { LUTRIS_GAME_UUID = "late" } })
  game("Wine game tagged after opening", w)
  w.floating = false
  emit("window.class", w)
  check("class change preserves a user's choice to tile", w.floating == false)
  emit("config.reloaded")
  check("reload preserves a user's choice to tile", w.floating == false)

  local changed = open("", { exe = "/usr/bin/some", initial = "" })
  changed.class = "steam_app_42"
  emit("window.class", changed)
  game("window whose class changes to a game", changed)

  local old = window("old.exe", { exe = "C:\\old\\old.exe", env = { HEROIC_APP_NAME = "old" } })
  emit("config.reloaded")
  check("reload tags an existing Wine game", tagged(old, "game"))
  check("reload does not change an existing window", old.floating == floating_default)

  local missing = open("missing.exe")
  other("unreadable process", missing)
  local bad = window("bad.exe")
  bad.pid = "../1"
  emit("window.open", bad)
  check("invalid pid is ignored", not tagged(bad, "game"))
  emit("window.open", nil)
  emit("window.class", nil)
  local broken = window("broken.exe", { exe = "C:\\b.exe", env = { LUTRIS_GAME_UUID = "b" } })
  broken.address = "invalid"
  emit("window.open", broken)
  check("invalid address dispatches nothing", not tagged(broken, "game"))
  local exploding = setmetatable({}, { __index = function() error("expired window") end })
  emit("window.open", exploding)
  check("expired window does not raise", true)
end
print(passed)
'''


class FloatingGamesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)

    def run_lua(self, mode, scenario):
        lua = shutil.which("lua") or shutil.which("lua5.4")
        if not lua:
            self.skipTest("lua is not installed")
        script = self.work / "harness.lua"
        script.write_text(LUA, encoding="utf-8")
        result = subprocess.run(
            [lua, str(script), str(HYPR / "rules.lua"), mode, scenario],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_tiling_opens_only_games_floating(self):
        self.run_lua("tiling", "open")

    def test_floating_opens_only_games_as_games(self):
        self.run_lua("floating", "open")

    def test_late_detection_in_tiling(self):
        self.run_lua("tiling", "late")

    def test_late_detection_in_floating(self):
        self.run_lua("floating", "late")

    def test_existing_installs_load_shared_rules(self):
        for profile in ("floating", "tiling"):
            text = (CORE / "desktops" / profile / "profile.conf").read_text(encoding="utf-8")
            self.assertIn("shared/hypr/rules.lua:hypr/rules.lua", text)
        main = (HYPR / "hyprland.lua").read_text(encoding="utf-8")
        self.assertLess(main.index('require("mode")'), main.index('require("rules")'))

    def test_mode_switches_keep_games_floating(self):
        if not shutil.which("jq") or not shutil.which("bash"):
            self.skipTest("jq and bash are required")
        bindir = self.work / "bin"
        home = self.work / "home"
        state = self.work / "state"
        run = self.work / "run"
        for d in (bindir, home / ".config" / "hypr", state / "demiarch", run):
            d.mkdir(parents=True)
        clients = self.work / "clients.json"

        def client(address, cls, floating, tags=None, x=0):
            return {
                "address": address, "class": cls, "initialClass": cls, "title": cls,
                "floating": floating, "mapped": True, "hidden": False, "fullscreen": 0,
                "pinned": False, "monitor": 0, "workspace": {"id": 1, "name": "1"},
                "tags": tags or [], "at": [x, 40], "size": [800, 600],
            }

        clients.write_text(json.dumps([
            client("0x1", "steam_app_730", True, ["game*"], 0),
            client("0x2", "winegame.exe", False, ["game"], 800),
            client("0x3", "steam", True, [], 0),
            client("0x4", "notepad++.exe", True, [], 800),
            client("0x5", "gamescope", False, [], 1600),
            client("0x6", "editor", False, ["demiarch-minimized"], 0),
            client("0x7", "native", True, ["gamemode"], 0),
            client("0x8", "steam_proton", True, [], 100),
            client("0x9", "content-game", True, ["game*"], 200),
            client("0xa", "winegame2.exe", True, ["game"], 300),
        ]), encoding="utf-8")
        mock = bindir / "hyprctl"
        mock.write_text(
            "#!" + sys.executable + "\n"
            + r'''import json, os, re, sys
path = os.environ["MOCK_CLIENTS"]
args = sys.argv[1:]
if args and args[0] == "-j":
    args = args[1:]
clients = json.load(open(path))
if args and args[0] == "clients":
    print(json.dumps(clients))
elif args and args[0] == "monitors":
    print(json.dumps([{"id": 0, "name": "DP-1", "x": 0, "y": 0, "width": 1920,
                       "height": 1080, "scale": 1, "transform": 0, "reserved": [0, 40, 0, 48],
                       "focused": True, "activeWorkspace": {"id": 1, "name": "1"}}]))
elif args and args[0] == "dispatch":
    d = args[1]
    m = re.search(r"address:(0x[0-9a-fA-F]+)", d)
    if m and "window.float(" in d:
        for c in clients:
            if c["address"] == m.group(1):
                if 'action = "set"' in d:
                    c["floating"] = True
                elif 'action = "unset"' in d:
                    c["floating"] = False
    if m and ("window.resize(" in d or "window.move(" in d):
        for c in clients:
            if c["address"] == m.group(1):
                x = re.search(r"x = (-?\d+)", d)
                y = re.search(r"y = (-?\d+)", d)
                if x and y:
                    key = "size" if "window.resize(" in d else "at"
                    c[key] = [int(x.group(1)), int(y.group(1))]
    with open(path + ".log", "a") as f:
        f.write(d + "\n")
        with open(path, "w") as f:
            json.dump(clients, f)
''',
            encoding="utf-8",
        )
        mock.chmod(0o755)
        pkill = bindir / "pkill"
        pkill.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        pkill.chmod(0o755)
        env = dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                   HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                   XDG_STATE_HOME=str(state), XDG_RUNTIME_DIR=str(run),
                   DEMIARCH_ROOT=str(CORE), HYPRLAND_INSTANCE_SIGNATURE="test",
                   MOCK_CLIENTS=str(clients), PYTHONDONTWRITEBYTECODE="1")

        def switch(mode):
            result = subprocess.run([str(CORE / "tools" / "mode"), mode], env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return {c["address"]: c for c in json.loads(clients.read_text(encoding="utf-8"))}

        (state / "demiarch" / "desktop-mode").write_text("floating\n", encoding="utf-8")
        tiled = switch("tiling")
        for address in ("0x1", "0x2", "0x5"):
            self.assertTrue(tiled[address]["floating"], address)
        for address in ("0x3", "0x4", "0x6", "0x7"):
            self.assertFalse(tiled[address]["floating"], address)
        self.assertEqual(tiled["0x1"]["size"], [800, 600])

        # The user moves and resizes floating games while in Tiling mode.
        changed = json.loads(clients.read_text(encoding="utf-8"))
        geometry_games = ("0x1", "0x8", "0x9", "0xa")
        for c in changed:
            if c["address"] in geometry_games:
                c["at"], c["size"] = [310, 220], [1024, 768]
        clients.write_text(json.dumps(changed), encoding="utf-8")
        saved = json.loads((run / "demiarch" / "floating-geometry.json").read_text(encoding="utf-8"))
        for address in geometry_games:
            self.assertIn(address, saved)
        Path(str(clients) + ".log").write_text("", encoding="utf-8")

        floating = switch("floating")
        log = Path(str(clients) + ".log").read_text(encoding="utf-8").splitlines()
        for address in geometry_games:
            self.assertEqual(floating[address]["at"], [310, 220], address)
            self.assertEqual(floating[address]["size"], [1024, 768], address)
            self.assertFalse(any(
                ("window.resize(" in line or "window.move(" in line)
                and line.endswith('window = "address:' + address + '" })')
                for line in log), address)
        self.assertEqual(floating["0x3"]["at"], [0, 40])
        self.assertEqual(floating["0x3"]["size"], [800, 600])
        self.assertTrue(any('window.move(' in line and 'address:0x3"' in line for line in log))
        for address in ("0x1", "0x2", "0x3", "0x4", "0x5", "0x7"):
            self.assertTrue(floating[address]["floating"], address)

        tiled = switch("tiling")
        for address in ("0x1", "0x2", "0x5"):
            self.assertTrue(tiled[address]["floating"], address)
        for address in ("0x3", "0x4", "0x7"):
            self.assertFalse(tiled[address]["floating"], address)


    def test_window_placement_skips_dynamic_game_tags_and_steam_proton(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("windowpos_601", HYPR / "windowpos.py")
        wp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wp)

        def window(cls, tags):
            return {"address": "0x1", "class": cls, "title": "Window", "tags": tags,
                    "mapped": True, "floating": True, "at": [100, 100], "size": [800, 600],
                    "workspace": {"id": 1, "name": "1"}}

        for cls, tags in (
            ("steam_proton", []),
            ("native-game", ["game*"]),
            ("winegame.exe", ["game"]),
            ("dialog-app", ["dialog*"]),
            ("menu-app", ["no-place*"]),
        ):
            with self.subTest(cls=cls, tags=tags):
                self.assertTrue(wp.never_placed(window(cls, tags)))
        for cls, tags in (
            ("steam", []),
            ("notepad++.exe", []),
            ("native", ["gamemode*"]),
            ("native", None),
        ):
            with self.subTest(cls=cls, tags=tags):
                self.assertFalse(wp.never_placed(window(cls, tags)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
