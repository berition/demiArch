#!/usr/bin/env python3
"""Tests for #531: Reduced Effects / Low-Power preset and the browser VA-API check.

The preset keeps its state in ~/.config/demiarch/reduced-effects.json and is applied as a
layer by user-settings.lua after the saved overrides, so hyprland-settings.json is never
changed and turning the preset off restores the previous or default values. demiarch-bar
pauses its border rotation in memory only. Settings -> Windows shows the switch.

Usage: xvfb-run -a python3 core/tests/test-reduced-effects-vaapi-531.py
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.dirname(TESTS_DIR)
HYPR_DIR = os.path.join(CORE_DIR, "desktops", "shared", "hypr")
TOOLS_DIR = os.path.join(CORE_DIR, "tools")
STORE_PY = os.path.join(HYPR_DIR, "hyprland-settings.py")
USER_LUA = os.path.join(HYPR_DIR, "user-settings.lua")

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"ok   {name}")
        passed += 1
    else:
        print(f"FAIL {name}" + (f" ({detail})" if detail else ""))
        failed += 1


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


work = tempfile.mkdtemp(prefix="reduced-effects-531-")
home = os.path.join(work, "home")
cfg = os.path.join(home, ".config")
os.makedirs(os.path.join(cfg, "demiarch"))
bindir = os.path.join(work, "bin")
os.makedirs(bindir)
hypr_log = os.path.join(work, "hyprctl.log")
with open(os.path.join(bindir, "hyprctl"), "w") as fh:
    fh.write(f'#!/bin/sh\necho "$@" >> "{hypr_log}"\nexit 0\n')
os.chmod(os.path.join(bindir, "hyprctl"), 0o755)

env = dict(os.environ)
env.update(
    HOME=home,
    XDG_CONFIG_HOME=cfg,
    PATH=bindir + os.pathsep + env.get("PATH", ""),
    HYPRLAND_INSTANCE_SIGNATURE="test-531",
)
for key in ("XDG_DATA_HOME",):
    env.pop(key, None)
os.environ.update({k: env[k] for k in ("HOME", "XDG_CONFIG_HOME", "PATH", "HYPRLAND_INSTANCE_SIGNATURE")})

state = os.path.join(cfg, "demiarch", "reduced-effects.json")
overrides = os.path.join(cfg, "demiarch", "hyprland-settings.json")
bar_json = os.path.join(cfg, "demiarch", "bar.json")


def cli(*args):
    res = subprocess.run(
        [sys.executable, STORE_PY, "reduced-effects", *args],
        capture_output=True, text=True, env=env, timeout=30,
    )
    return res.returncode, res.stdout, res.stderr


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def reloads():
    if not os.path.exists(hypr_log):
        return 0
    return sum(1 for line in open(hypr_log) if line.strip() == "reload")


# ---- state file and CLI ----
rc, out, _ = cli("status")
check("cli: status is off without a state file", rc == 0 and "off" in out and not os.path.exists(state), out)

subprocess.run([sys.executable, STORE_PY, "set", "decoration:blur:enabled", "true"],
               capture_output=True, text=True, env=env, timeout=30)
subprocess.run([sys.executable, STORE_PY, "set", "decoration:wobble:enabled", "true"],
               capture_output=True, text=True, env=env, timeout=30)
before_overrides = read(overrides)
with open(bar_json, "w") as fh:
    fh.write('{"animate_border_angle": true}\n')
before_bar = read(bar_json)

before_reloads = reloads()
rc, out, err = cli("on")
check("cli: on writes the state file", rc == 0 and json.loads(read(state)) == {"enabled": True}, out + err)
check("cli: on reloads Hyprland", reloads() > before_reloads)
check("cli: on leaves hyprland-settings.json unchanged", read(overrides) == before_overrides)
check("cli: on leaves bar.json unchanged", read(bar_json) == before_bar)
check("cli: state file is private (0600)", stat.S_IMODE(os.stat(state).st_mode) == 0o600,
      oct(stat.S_IMODE(os.stat(state).st_mode)))
leftovers = [n for n in os.listdir(os.path.join(cfg, "demiarch")) if n.startswith(".hyprland-settings.")]
check("cli: atomic write leaves no temp files", not leftovers, str(leftovers))

rc, out, _ = cli("status", "--json")
info = json.loads(out) if rc == 0 else {}
check("cli: status --json reports on and the saved values",
      info.get("enabled") is True and info.get("saved", {}).get("decoration:blur:enabled", {}).get("value") is True,
      out)

rc, out, _ = cli("toggle")
check("cli: toggle turns it off", rc == 0 and json.loads(read(state)) == {"enabled": False}, out)
rc, out, _ = cli("off")
check("cli: off when already off succeeds", rc == 0 and "off" in out, out)
rc, out, _ = cli("bogus")
check("cli: unknown action is rejected", rc == 1)
check("cli: off restores nothing because overrides were never changed", read(overrides) == before_overrides)

# Symlink refusal.
os.remove(state)
target = os.path.join(work, "elsewhere.json")
with open(target, "w") as fh:
    fh.write('{"enabled": false}\n')
os.symlink(target, state)
rc, out, err = cli("on")
check("cli: refuses to write through a symlinked state file",
      rc == 1 and "symlink" in err and read(target) == '{"enabled": false}\n', err)
store = load("store_531", STORE_PY)
check("state: a symlinked state file reads as off", store.reduced_effects_enabled(env) is False)
os.remove(state)
with open(state, "w") as fh:
    fh.write("not json")
check("state: an unreadable state file reads as off", store.reduced_effects_enabled(env) is False)
os.remove(state)

# demiarch tool wrapper
tool = os.path.join(TOOLS_DIR, "reduced-effects")
tool_env = dict(env, DEMIARCH_ROOT=CORE_DIR)
res = subprocess.run([tool, "on"], capture_output=True, text=True, env=tool_env, timeout=30)
check("demiarch reduced-effects on turns the preset on",
      res.returncode == 0 and store.reduced_effects_enabled(env) is True, res.stdout + res.stderr)
res = subprocess.run([tool, "status"], capture_output=True, text=True, env=tool_env, timeout=30)
check("demiarch reduced-effects status reports on", "on" in res.stdout, res.stdout)

# ---- Lua overlay ----
lua = shutil.which("lua") or shutil.which("lua5.4")
mock = os.path.join(work, "mock.lua")
with open(mock, "w") as fh:
    fh.write('''
calls = {}
local function enc(v)
  if type(v) == "table" then
    local parts = {}
    local keys = {}
    for k in pairs(v) do keys[#keys + 1] = k end
    table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
    for _, k in ipairs(keys) do parts[#parts + 1] = tostring(k) .. "=" .. enc(v[k]) end
    return "{" .. table.concat(parts, ",") .. "}"
  end
  return tostring(v)
end
hl = {
  config = function(t) calls[#calls + 1] = "config " .. enc(t) end,
  animation = function(t) calls[#calls + 1] = "animation " .. enc(t) end,
  env = function(k, v) calls[#calls + 1] = "env " .. k end,
  get_config = function(_) return nil end,
}
''')


def run_lua():
    res = subprocess.run([lua, mock.replace("mock.lua", "run.lua")], capture_output=True, text=True,
                         env=env, timeout=30)
    return res.returncode, res.stdout, res.stderr


with open(os.path.join(work, "run.lua"), "w") as fh:
    fh.write(f'dofile("{mock}")\ndofile("{USER_LUA}")\nfor _, c in ipairs(calls) do print(c) end\n')


def lua_calls():
    rc, out, err = run_lua()
    return rc, [line for line in out.splitlines() if line], err


PRESET_CONFIG = "config {animations={enabled=false},decoration={blur={enabled=false},shadow={enabled=false},wobble={enabled=false}}}"
PRESET_ANIM = "animation {enabled=false,leaf=borderangle}"
lua_overrides = os.path.join(cfg, "demiarch", "hyprland-settings.lua")

if lua is None:
    check("lua: interpreter available", False, "lua not found")
else:
    # Preset on, no overrides file.
    for p in (lua_overrides,):
        if os.path.exists(p):
            os.remove(p)
    with open(state, "w") as fh:
        fh.write('{"enabled": true}\n')
    rc, calls, err = lua_calls()
    check("lua: preset applies with no overrides file",
          rc == 0 and PRESET_CONFIG in calls and PRESET_ANIM in calls, str(calls) + err)
    check("lua: preset is the last thing applied",
          calls[-2:] == [PRESET_CONFIG, PRESET_ANIM], str(calls))

    # Preset on, with saved overrides that turn blur back on: the preset still wins, after them.
    subprocess.run([sys.executable, STORE_PY, "set", "decoration:blur:enabled", "true"],
                   capture_output=True, text=True, env=env, timeout=30)
    saved_lua = read(lua_overrides)
    rc, calls, err = lua_calls()
    user_cfg = [i for i, c in enumerate(calls) if c.startswith("config") and "blur={enabled=true}" in c]
    check("lua: saved overrides load, and the preset overrides them afterwards",
          rc == 0 and user_cfg and calls.index(PRESET_CONFIG) > user_cfg[0]
          and calls[-2:] == [PRESET_CONFIG, PRESET_ANIM], str(calls) + err)

    # Preset off: nothing from the preset, saved overrides unchanged.
    with open(state, "w") as fh:
        fh.write('{"enabled": false}\n')
    rc, calls_off, err = lua_calls()
    check("lua: preset off applies no preset layer (overrides restored as saved)",
          rc == 0 and PRESET_CONFIG not in calls_off and PRESET_ANIM not in calls_off
          and any("blur={enabled=true}" in c for c in calls_off), str(calls_off) + err)
    check("lua: turning the preset off leaves the generated overrides file unchanged",
          read(lua_overrides) == saved_lua)
    os.remove(state)
    rc, calls_missing, _ = lua_calls()
    check("lua: missing state file behaves like off", calls_missing == calls_off, str(calls_missing))

# ---- bar border rotation ----
bar = load("bar_531", os.path.join(HYPR_DIR, "demiarch-bar.py"))
with open(state, "w") as fh:
    fh.write('{"enabled": true}\n')
cfg_in = {"animate_border_angle": True, "visible": True}
out_cfg = bar.apply_reduced_effects(cfg_in)
check("bar: preset on pauses the border rotation in memory",
      out_cfg["animate_border_angle"] is False and cfg_in["animate_border_angle"] is True)
check("bar: preset on does not write bar.json", read(bar_json) == before_bar)
with open(state, "w") as fh:
    fh.write('{"enabled": false}\n')
check("bar: preset off keeps the user's border rotation",
      bar.apply_reduced_effects({"animate_border_angle": True})["animate_border_angle"] is True)
os.remove(state)
check("bar: no state file keeps the user's border rotation",
      bar.apply_reduced_effects({"animate_border_angle": True})["animate_border_angle"] is True)
src = read(os.path.join(HYPR_DIR, "demiarch-bar.py"))
check("bar: runtime config loads apply the preset (start, reload signal, config event)",
      src.count("self.cfg = apply_reduced_effects(load_config(resolve_hyprland=True))") == 3)
check("bar: CLI status and get read bar.json without the preset overlay",
      "cfg = load_config()\n" in src)

# ---- VA-API check ----
sysroot = os.path.join(work, "sysroot")


def make_gpu(root, card, vendor, driver):
    dev = os.path.join(root, "sys", "class", "drm", card, "device")
    os.makedirs(dev, exist_ok=True)
    with open(os.path.join(dev, "vendor"), "w") as fh:
        fh.write(vendor + "\n")
    os.symlink(f"/bus/pci/drivers/{driver}", os.path.join(dev, "driver"))


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").close()


make_gpu(sysroot, "card0", "0x8086", "i915")
make_gpu(sysroot, "card1", "0x1002", "amdgpu")
touch(os.path.join(sysroot, "usr", "lib", "libva.so.2"))
touch(os.path.join(sysroot, "usr", "lib", "dri", "iHD_drv_video.so"))
touch(os.path.join(sysroot, "usr", "lib", "dri", "radeonsi_drv_video.so"))
va_home = os.path.join(work, "vahome")
os.makedirs(os.path.join(va_home, ".config"))
vtool = os.path.join(TOOLS_DIR, "video-decode")


def va(*args, root=sysroot, home_dir=va_home):
    e = dict(env, HOME=home_dir, XDG_CONFIG_HOME=os.path.join(home_dir, ".config"), DEMIARCH_SYSROOT=root)
    res = subprocess.run([vtool, *args], capture_output=True, text=True, env=e, timeout=30)
    return res.returncode, res.stdout, res.stderr


rc, out, err = va("--json")
data = json.loads(out) if out.strip().startswith("{") else {}
vendors = {g["vendor"]: g["va_driver"] for g in data.get("gpus", [])}
check("va-api: Intel and AMD with their VA-API drivers are ready",
      rc == 0 and data.get("ready") is True and vendors == {"intel": "installed", "amd": "installed"},
      out + err)
check("va-api: Brave and Firefox default to hardware decode without flags",
      data.get("brave_hardware_decode") == "default" and data.get("firefox_hardware_decode") == "default", out)

os.remove(os.path.join(sysroot, "usr", "lib", "dri", "iHD_drv_video.so"))
rc, out, _ = va()
check("va-api: missing Intel media driver is reported", rc == 1 and "intel" in out and "missing" in out, out)
touch(os.path.join(sysroot, "usr", "lib", "dri", "iHD_drv_video.so"))

brave_flags = os.path.join(va_home, ".config", "brave-origin-flags.conf")
with open(brave_flags, "w") as fh:
    fh.write("# NVIDIA workaround\n--disable-features=WaylandWpColorManagerV1\n")
rc, out, _ = va("--json")
check("va-api: NVIDIA color-management workaround flag is not treated as disabling decode",
      rc == 0 and json.loads(out)["brave_hardware_decode"] == "default", out)
with open(brave_flags, "w") as fh:
    fh.write("--disable-features=AcceleratedVideoDecodeLinuxGL\n")
rc, out, _ = va("--json")
check("va-api: Brave flags that disable hardware decode are reported",
      rc == 1 and json.loads(out)["brave_hardware_decode"] == "disabled", out)
os.remove(brave_flags)

prof = os.path.join(va_home, ".mozilla", "firefox", "abcd.default")
os.makedirs(prof)
with open(os.path.join(prof, "user.js"), "w") as fh:
    fh.write('user_pref("media.hardware-video-decoding.enabled", false);\n')
rc, out, _ = va("--json")
check("va-api: Firefox preference disabling hardware decode is reported",
      rc == 1 and json.loads(out)["firefox_hardware_decode"] == "disabled", out)

repo = os.path.dirname(CORE_DIR)
hw = read(os.path.join(CORE_DIR, "lib", "hardware.sh"))
check("va-api: Intel installs intel-media-driver and every GPU gets mesa",
      "packages+=(vulkan-intel intel-media-driver)" in hw and "packages+=(mesa)" in hw)
setup = read(os.path.join(CORE_DIR, "lib", "desktop.sh"))
check("va-api: Brave flags file is only written on NVIDIA, and only when missing",
      'if [[ -n $HW_NVIDIA_DRIVER && ! -e $home/.config/brave-origin-flags.conf ]]; then' in setup)

# ---- Windows settings UI ----
try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
except Exception as exc:  # pragma: no cover
    Gtk = None
    check("ui: GTK3 available", False, str(exc))

if Gtk is not None and os.environ.get("DISPLAY"):
    sys.path.insert(0, HYPR_DIR)
    import demiarch_gtk as dg
    dg.init()
    wm = load("windows_531", os.path.join(HYPR_DIR, "windows-settings.py"))
    wa = wm.WindowsSettings(dg, Gtk)
    wa.win.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    check("ui: switch is off when the preset is off", not wa.reduced_switch.get_active())
    wa.reduced_switch.set_active(True)
    while Gtk.events_pending():
        Gtk.main_iteration()
    check("ui: turning the switch on enables the preset", store.reduced_effects_enabled(env) is True)
    wa.reduced_switch.set_active(False)
    while Gtk.events_pending():
        Gtk.main_iteration()
    check("ui: turning the switch off disables the preset", store.reduced_effects_enabled(env) is False)
    wa.reduced_switch.set_active(True)
    while Gtk.events_pending():
        Gtk.main_iteration()
    wa.on_reset(None)
    while Gtk.events_pending():
        Gtk.main_iteration()
    check("ui: Reset to defaults turns the preset off and the switch follows",
          store.reduced_effects_enabled(env) is False and not wa.reduced_switch.get_active())
    wa.win.destroy()
elif Gtk is not None:
    check("ui: DISPLAY available (run under xvfb-run -a)", False)

shutil.rmtree(work, ignore_errors=True)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
