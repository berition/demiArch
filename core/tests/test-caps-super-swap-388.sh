#!/usr/bin/env bash
# Regression tests for #388: Settings -> Keyboard (and "keyboard.sh") swaps the Caps Lock key
# and the Super (Windows) keys. Off by default. Saved in ~/.config/demiarch/caps-super-swap and
# read by mode-common.lua on every start and reload. xkeyboard-config has no swap option for
# these two keys, so when it is on, caps-super-swap.py compiles a keymap with libxkbcommon from
# the keyboard settings in effect, exchanges the keys, and Hyprland loads it via input:kb_file.
# Mock hyprctl and notify-send. No Hyprland session.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
hypr=$repo/desktops/shared/hypr
common=$hypr/mode-common.lua
keyboard_sh=$hypr/keyboard.sh
swap_py=$hypr/caps-super-swap.py

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

home=$work/home
cfgdir=$home/.config/demiarch
cfg=$cfgdir/caps-super-swap
keymap=$cfgdir/caps-super-swap.keymap
bin=$work/bin
log=$work/hyprctl.log
mkdir -p "$cfgdir" "$home/.config/hypr" "$home/.local/state/demiarch" "$bin"
cat > "$bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$W_LOG"
MOCK
cat > "$bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$bin/hyprctl" "$bin/notify-send"

run() {
  env HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state" \
    W_LOG="$log" PATH="$bin:$PATH" "$@"
}
fresh() {
  rm -rf "$cfgdir" "$home/.config/hypr" "$home/.local/state/demiarch"
  mkdir -p "$cfgdir" "$home/.config/hypr" "$home/.local/state/demiarch"
  # Installed as ~/.config/hypr/caps-super-swap.py by the profile links.
  ln -s "$swap_py" "$home/.config/hypr/caps-super-swap.py"
  : > "$log"
}

# keymap_keys FILE: "CAPS=... LWIN=... RWIN=..." first symbols, plus the modifier maps of each.
keymap_keys() {
  python3 - "$1" <<'PY'
import ctypes, sys
lib = ctypes.CDLL("libxkbcommon.so.0")
lib.xkb_context_new.restype = ctypes.c_void_p
lib.xkb_keymap_new_from_string.restype = ctypes.c_void_p
lib.xkb_keymap_new_from_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
                                           ctypes.c_int]
lib.xkb_keymap_get_as_string.restype = ctypes.c_void_p
lib.xkb_keymap_get_as_string.argtypes = [ctypes.c_void_p, ctypes.c_int]
ctx = lib.xkb_context_new(0)
km = lib.xkb_keymap_new_from_string(ctx, open(sys.argv[1], "rb").read(), 1, 0)
if not km:
    print("COMPILE_FAILED"); sys.exit(1)
lines = ctypes.cast(lib.xkb_keymap_get_as_string(km, 1), ctypes.c_char_p).value.decode().splitlines()
for key in ("CAPS", "LWIN", "RWIN"):
    for i, l in enumerate(lines):
        if l.strip().startswith("key <%s>" % key):
            j = i
            block = [l]
            while "};" not in lines[j]:
                j += 1
                block.append(lines[j])
            text = " ".join(block)
            marker = "symbols[Group1]="
            body = text[text.index(marker) + len(marker):] if marker in text else text
            syms = body[body.index("[") + 1:body.index("]")].replace(" ", "").split(",")
            print("%s=%s" % (key, syms[0]))
            break
for l in lines:
    if "modifier_map" in l:
        name = l.split()[1]
        keys = l[l.index("{") + 1:l.index("}")].replace(" ", "").split(",")
        for key in ("CAPS", "LWIN", "RWIN"):
            if "<%s>" % key in keys:
                print("mod:%s=%s" % (key, name))
PY
}

# ── Defaults and CLI ─────────────────────────────────────────────────────────────────────
default_off() {
  fresh
  [[ $(run bash "$keyboard_sh" get) == off ]] || return 1
  [[ $(run bash "$keyboard_sh" status) == "$(printf 'Swap Caps Lock and Super: off\nlast: none')" ]] || return 1
  [[ $(run python3 "$swap_py" get) == off ]] || return 1
  [[ ! -e $cfg && ! -e $keymap ]]
}
check "default off when no config file exists (status, get, last none)" default_off

cli_set() {
  fresh
  [[ $(run bash "$keyboard_sh" set on) == "Swap Caps Lock and Super: on" ]] || return 1
  [[ $(cat "$cfg") == on ]] || return 1
  [[ $(run bash "$keyboard_sh" get) == on ]] || return 1
  [[ $(run bash "$keyboard_sh" last) == "set on" ]] || return 1
  [[ $(run bash "$keyboard_sh" status) == "$(printf 'Swap Caps Lock and Super: on\nlast: set on')" ]] || return 1
  [[ $(run bash "$keyboard_sh" toggle) == "Swap Caps Lock and Super: off" ]] || return 1
  [[ $(run bash "$keyboard_sh" get) == off ]] || return 1
  [[ $(run bash "$keyboard_sh" toggle) == "Swap Caps Lock and Super: on" ]] || return 1
  [[ $(run bash "$keyboard_sh" set OFF) == "Swap Caps Lock and Super: off" ]] || return 1
  [[ $(run bash "$keyboard_sh" set true) == "Swap Caps Lock and Super: on" ]] || return 1
  run bash "$keyboard_sh" set off >/dev/null
}
check "CLI: set on|off and toggle save the choice, status and last report it" cli_set

cli_dry() {
  fresh
  local out
  out=$(run bash "$keyboard_sh" set on --dry-run) || return 1
  [[ $out == "dry-run: would set Swap Caps Lock and Super from off to on and reload Hyprland" ]] || return 1
  [[ ! -e $cfg ]] || return 1
  run bash "$keyboard_sh" set on >/dev/null
  out=$(run bash "$keyboard_sh" --dry-run toggle) || return 1
  [[ $out == "dry-run: would set Swap Caps Lock and Super from on to off and reload Hyprland" ]] || return 1
  out=$(run bash "$keyboard_sh" set on --dry-run) || return 1
  [[ $out == "dry-run: Swap Caps Lock and Super is already on; nothing would change" ]] || return 1
  [[ $(cat "$cfg") == on ]] || return 1
  [[ ! -s $log ]]
}
check "CLI: --dry-run prints the change and writes nothing" cli_dry

cli_invalid() {
  fresh
  local v rc
  for v in maybe "" onoff 2 swap; do
    rc=0; run bash "$keyboard_sh" set "$v" >/dev/null 2>"$work/err" || rc=$?
    (( rc != 0 )) || return 1
    grep -q "invalid choice" "$work/err" || return 1
  done
  rc=0; run bash "$keyboard_sh" set >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run bash "$keyboard_sh" bogus >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run bash "$keyboard_sh" --dry-run status >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run bash "$keyboard_sh" toggle extra >/dev/null 2>&1 || rc=$?
  (( rc != 0 )) || return 1
  [[ ! -e $cfg ]]
}
check "CLI: invalid values and bad arguments are rejected without writing" cli_invalid

reload_live() {
  fresh
  run env HYPRLAND_INSTANCE_SIGNATURE=test-388 bash "$keyboard_sh" set on >/dev/null || return 1
  grep -qx 'hyprctl reload' "$log" || return 1
  : > "$log"
  run env HYPRLAND_INSTANCE_SIGNATURE=test-388 bash "$keyboard_sh" toggle >/dev/null || return 1
  grep -qx 'hyprctl reload' "$log" || return 1
  : > "$log"
  run env HYPRLAND_INSTANCE_SIGNATURE=test-388 bash "$keyboard_sh" set on --dry-run >/dev/null || return 1
  [[ ! -s $log ]] || return 1
  : > "$log"
  run bash "$keyboard_sh" set on >/dev/null || return 1
  [[ ! -s $log ]]
}
check "live apply: set and toggle reload Hyprland (not on --dry-run or outside Hyprland)" reload_live

corrupt_state() {
  fresh
  printf 'maybe\n' > "$cfg"
  [[ $(run bash "$keyboard_sh" get) == off ]] || return 1
  printf '\n' > "$cfg"
  [[ $(run bash "$keyboard_sh" get) == off ]]
}
check "a corrupt or empty state file reads as off" corrupt_state

# ── Keymap compilation with libxkbcommon ─────────────────────────────────────────────────
keymap_default() {
  fresh
  local out
  run python3 "$swap_py" render >/dev/null || return 1
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'CAPS=Super_L' <<< "$out" || return 1
  grep -qx 'LWIN=Caps_Lock' <<< "$out" || return 1
  grep -qx 'RWIN=Caps_Lock' <<< "$out" || return 1
  grep -qx 'mod:CAPS=Mod4' <<< "$out" || return 1
  grep -qx 'mod:LWIN=Lock' <<< "$out" || return 1
  grep -qx 'mod:RWIN=Lock' <<< "$out" || return 1
  ! grep -qx 'mod:CAPS=Lock' <<< "$out" || return 1
  ! grep -qx 'mod:LWIN=Mod4' <<< "$out"
}
check "keymap: Caps Lock becomes Super_L (Mod4), both Super keys become Caps_Lock (Lock)" \
  keymap_default

keymap_options() {
  fresh
  local out
  run python3 "$swap_py" render --options 'compose:ralt' >/dev/null || return 1
  grep -q 'Multi_key' "$keymap" || return 1
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'CAPS=Super_L' <<< "$out" || return 1
  grep -qx 'LWIN=Caps_Lock' <<< "$out" || return 1
  run python3 "$swap_py" render --options 'compose:ralt,ctrl:nocaps' >/dev/null || return 1
  grep -q 'Multi_key' "$keymap" || return 1
  out=$(keymap_keys "$keymap") || return 1
  # ctrl:nocaps made Caps Lock a Control key; after the swap the Super keys are Control.
  grep -qx 'CAPS=Super_L' <<< "$out" || return 1
  grep -qx 'LWIN=Control_L' <<< "$out" || return 1
  grep -qx 'RWIN=Control_L' <<< "$out" || return 1
  grep -qx 'mod:LWIN=Control' <<< "$out" || return 1
  grep -qx 'mod:CAPS=Mod4' <<< "$out" || return 1
  run python3 "$swap_py" render --options 'caps:swapescape' >/dev/null || return 1
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'LWIN=Escape' <<< "$out" || return 1
  grep -qx 'CAPS=Super_L' <<< "$out" || return 1
  run python3 "$swap_py" render --layout de --options 'compose:ralt' >/dev/null || return 1
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'CAPS=Super_L' <<< "$out" || return 1
  grep -qx 'RWIN=Caps_Lock' <<< "$out" || return 1
  # A bad layout still gives a working swapped keymap (falls back to us).
  run python3 "$swap_py" render --layout 'no-such-layout' >/dev/null || return 1
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'CAPS=Super_L' <<< "$out"
}
check "keymap: compose:ralt, ctrl:nocaps, caps:swapescape and other layouts are preserved" \
  keymap_options

keymap_user_file() {
  fresh
  cat > "$home/.config/hypr/custom.xkb" <<'XKB'
xkb_keymap {
	xkb_keycodes  { include "evdev+aliases(qwerty)"	};
	xkb_types     { include "complete"	};
	xkb_compat    { include "complete"	};
	xkb_symbols   { include "pc+us+inet(evdev)+compose(ralt)"	};
	xkb_geometry  { include "pc(pc105)"	};
};
XKB
  run python3 "$swap_py" render --kb-file "$home/.config/hypr/custom.xkb" >/dev/null || return 1
  grep -q 'Multi_key' "$keymap" || return 1
  local out
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'CAPS=Super_L' <<< "$out" || return 1
  grep -qx 'LWIN=Caps_Lock' <<< "$out"
}
check "keymap: a user's own kb_file keymap is swapped and keeps its options" keymap_user_file

# ── Symlinks ─────────────────────────────────────────────────────────────────────────────
symlink_file() {
  fresh
  printf 'on\n' > "$work/elsewhere"
  ln -s "$work/elsewhere" "$cfg"
  [[ $(run bash "$keyboard_sh" get) == off ]] || return 1
  local rc=0
  run bash "$keyboard_sh" set off >/dev/null 2>"$work/err" || rc=$?
  (( rc != 0 )) || return 1
  grep -q 'refusing to replace symlink' "$work/err" || return 1
  [[ -L $cfg ]] || return 1
  [[ $(cat "$work/elsewhere") == on ]] || return 1
  rm -f "$cfg"
}
check "a symlinked state file is ignored on read and refused on write" symlink_file

symlink_keymap() {
  fresh
  printf 'keep\n' > "$work/keymap-target"
  ln -s "$work/keymap-target" "$keymap"
  local rc=0
  run python3 "$swap_py" render >/dev/null 2>"$work/err" || rc=$?
  (( rc != 0 )) || return 1
  grep -q 'refusing to replace symlink' "$work/err" || return 1
  [[ $(cat "$work/keymap-target") == keep ]] || return 1
  rm -f "$keymap"
}
check "a symlinked keymap file is refused on write" symlink_keymap

symlink_parent() {
  fresh
  local real=$work/real-demiarch rc=0
  rm -rf "$real"
  mkdir -p "$real"
  printf 'on\n' > "$real/caps-super-swap"
  rm -rf "$cfgdir"
  ln -s "$real" "$cfgdir"
  [[ $(run bash "$keyboard_sh" get) == off ]] || return 1
  run bash "$keyboard_sh" set off >/dev/null 2>"$work/err" || rc=$?
  (( rc != 0 )) || return 1
  grep -q 'refusing to write through symlink' "$work/err" || return 1
  grep -qi traceback "$work/err" && return 1
  rc=0
  run python3 "$swap_py" render >/dev/null 2>"$work/err" || rc=$?
  (( rc != 0 )) || return 1
  [[ ! -e $real/caps-super-swap.keymap ]] || return 1
  [[ $(cat "$real/caps-super-swap") == on ]] || return 1
  rm -f "$cfgdir"
  mkdir -p "$cfgdir"
}
check "a symlinked ~/.config/demiarch is ignored on read and refused on write" symlink_parent

# ── Lua: mode-common.lua under a stubbed hl ──────────────────────────────────────────────
cat > "$work/stub.lua" <<'LUA'
local configs = {}
local function rec(t, p)
  for k, v in pairs(t) do
    local key = p == "" and k or p .. "." .. k
    if type(v) == "table" and v[1] == nil then rec(v, key)
    else configs[key] = type(v) == "table" and table.concat(v, ",") or tostring(v) end
  end
end
local noop = function() end
hl = {
  dsp = { focus = noop, exec_cmd = noop, layout = noop, cursor = { move = noop },
    window = { cycle_next = noop, alter_zorder = noop, fullscreen = noop, float = noop,
      swap = noop, move = noop, resize = noop, drag = noop, close = noop } },
  plugin = { hyprbars = { add_button = noop } },
  workspace_rule = noop, window_rule = noop, layer_rule = noop, monitor = noop,
  config = function(c) rec(c, "") end,
  get_config = function() return nil end,
  on = noop, bind = noop, dispatch = noop, exec_cmd = noop,
  get_active_window = function() return nil end,
}
dofile(arg[1])
local keys = {}
for k in pairs(configs) do keys[#keys + 1] = k end
table.sort(keys)
for _, k in ipairs(keys) do print(k .. "=" .. configs[k]) end
LUA

lua_config() {
  env -u HYPRLAND_INSTANCE_SIGNATURE HOME="$home" XDG_CONFIG_HOME="$home/.config" \
    XDG_STATE_HOME="$home/.local/state" PATH="$bin:$PATH" lua "$work/stub.lua" "$common"
}

lua_off() {
  fresh
  local out
  out=$(lua_config) || return 1
  ! grep -q '^input.kb_file=' <<< "$out" || return 1
  grep -qx 'input.follow_mouse=2' <<< "$out" || return 1
  printf 'off\n' > "$cfg"
  out=$(lua_config) || return 1
  ! grep -q '^input.kb_file=' <<< "$out" || return 1
  [[ ! -e $keymap ]]
}
check "Lua: off (no file or saved off) leaves input.kb_file unset" lua_off

lua_on() {
  fresh
  printf 'return {\n  keymap = "de",\n  natural_scroll = false,\n}\n' > "$home/.config/hypr/hardware.lua"
  run bash "$keyboard_sh" set on >/dev/null || return 1
  local out
  out=$(lua_config) || return 1
  grep -qx "input.kb_file=$keymap" <<< "$out" || return 1
  grep -qx 'general.layout=dwindle' <<< "$out" || return 1
  # The hardware keymap (de) is used for the generated keymap.
  grep -q 'udiaeresis' "$keymap"
}
check "Lua: on sets input.kb_file to the generated keymap, using the hardware keymap" lua_on

lua_options() {
  fresh
  cat > "$home/.config/hypr/hardware.lua" <<'EOF'
hl.config({ input = { kb_options = "compose:ralt,ctrl:nocaps" } })
return {
  keymap = "us",
  natural_scroll = false,
}
EOF
  printf 'on\n' > "$cfg"
  local out
  out=$(lua_config) || return 1
  grep -qx "input.kb_file=$keymap" <<< "$out" || return 1
  grep -q 'Multi_key' "$keymap" || return 1
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'CAPS=Super_L' <<< "$out" || return 1
  grep -qx 'LWIN=Control_L' <<< "$out" || return 1
  # display.lua is loaded after hardware and wins.
  printf 'hl.config({ input = { kb_options = "compose:ralt" } })\n' > "$home/.config/hypr/display.lua"
  lua_config >/dev/null || return 1
  out=$(keymap_keys "$keymap") || return 1
  grep -qx 'LWIN=Caps_Lock' <<< "$out" || return 1
  grep -q 'Multi_key' "$keymap"
}
check "Lua: kb_options from hardware.lua and display.lua are kept in the swapped keymap" lua_options

lua_bad_state() {
  fresh
  local out
  mkdir -p "$cfg"
  out=$(lua_config) || return 1
  ! grep -q '^input.kb_file=' <<< "$out" || return 1
  rm -rf "$cfg"
  printf 'garbage value\n' > "$cfg"
  out=$(lua_config) || return 1
  ! grep -q '^input.kb_file=' <<< "$out" || return 1
  rm -f "$cfg"
  printf 'on\n' > "$work/linked-on"
  ln -s "$work/linked-on" "$cfg"
  out=$(lua_config) || return 1
  ! grep -q '^input.kb_file=' <<< "$out" || return 1
  rm -f "$cfg"
  local real=$work/real-demiarch2
  rm -rf "$real"; mkdir -p "$real"
  printf 'on\n' > "$real/caps-super-swap"
  rm -rf "$cfgdir"
  ln -s "$real" "$cfgdir"
  out=$(lua_config) || return 1
  ! grep -q '^input.kb_file=' <<< "$out" || return 1
  [[ ! -e $real/caps-super-swap.keymap ]] || return 1
  rm -f "$cfgdir"; mkdir -p "$cfgdir"
  # A symlinked keymap path: render refuses, so kb_file stays unset and config still loads.
  printf 'on\n' > "$cfg"
  printf 'keep\n' > "$work/keymap-target"
  ln -s "$work/keymap-target" "$keymap"
  out=$(lua_config) || return 1
  ! grep -q '^input.kb_file=' <<< "$out" || return 1
  [[ $(cat "$work/keymap-target") == keep ]]
}
check "Lua: directory, corrupt, symlinked state or keymap, symlinked folder fall back to off" \
  lua_bad_state

# ── Profiles, persistence and the GTK3 window ────────────────────────────────────────────
profiles_link() {
  local p f
  for p in floating tiling; do
    for f in keyboard.sh keyboard-settings.py caps-super-swap.py; do
      grep -q "shared/hypr/$f:hypr/$f" "$repo/desktops/$p/profile.conf" || return 1
    done
  done
  [[ -x $keyboard_sh && -x $swap_py && -x $hypr/keyboard-settings.py ]] || return 1
  local d=$repo/desktops/shared/settings-apps/demiarch-keyboard.desktop
  grep -qx 'X-demiArch-Action=keyboard.sh' "$d" || return 1
  grep -qx 'GenericName=Settings' "$d" || return 1
  desktop-file-validate "$d"
}
check "scripts are executable and linked in both profiles; Keyboard hub entry validates" \
  profiles_link

persists() {
  # ~/.config/demiarch is the account's own folder: no profile links anything into it.
  ! grep -q ':demiarch/' "$repo/desktops/floating/profile.conf" "$repo/desktops/tiling/profile.conf"
}
check "the saved choice lives in ~/.config/demiarch, which updates never replace" persists

status_text() {
  # #465: toggling reports "Swap Caps Lock and Super: on|off" without "(Hyprland reloaded)".
  grep -q 'set_status("Swap Caps Lock and Super: %s" % value)' "$hypr/keyboard-settings.py" || return 1
  ! grep -q 'Hyprland reloaded' "$hypr/keyboard-settings.py"
}
check "Keyboard settings status has no '(Hyprland reloaded)' (#465)" status_text

if command -v xvfb-run >/dev/null && python3 -c 'import gi' 2>/dev/null; then
  fresh
  cat > "$work/gtk.py" <<EOF
import importlib.util, os, sys
H = "$hypr"
sys.path.insert(0, H)
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_gtk as dg
dg.init()
spec = importlib.util.spec_from_file_location("ks", os.path.join(H, "keyboard-settings.py"))
ks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ks)
assert ks.read_settings()["swap_caps_super"] == "off"
app = ks.KeyboardSettings(dg, Gtk)
assert isinstance(app.win, dg.SettingsWindow)
assert not app.switch.get_active()
app.switch.set_active(True)
assert ks.read_settings()["swap_caps_super"] == "on", ks.read_settings()
# #465: the status names the new state without "(Hyprland reloaded)".
status = app.win.status.get_text()
assert status == "Swap Caps Lock and Super: on", status
assert "(Hyprland reloaded)" not in status, status
app.switch.set_active(False)
assert ks.read_settings()["swap_caps_super"] == "off"
status = app.win.status.get_text()
assert status == "Swap Caps Lock and Super: off", status
assert "(Hyprland reloaded)" not in status, status
app.switch.set_active(True)
app.on_reset()
assert ks.read_settings()["swap_caps_super"] == "off"
assert not app.switch.get_active()
app.win.destroy()
print("GTK_OK")
EOF
  gtk_ui() {
    local out
    out=$(run env HYPRLAND_INSTANCE_SIGNATURE=test-388 xvfb-run -a python3 "$work/gtk.py" 2>&1) \
      || { printf '%s\n' "$out"; return 1; }
    grep -qx GTK_OK <<< "$out" || return 1
    grep -qx 'hyprctl reload' "$log" || return 1
    local dump
    dump=$(run bash "$keyboard_sh" settings --json) || return 1
    grep -q '"swap_caps_super": "off"' <<< "$dump"
  }
  check "GTK3 Keyboard settings: the switch saves on and off, reset turns it off" gtk_ui
else
  echo "  SKIP  GTK3 Keyboard settings (xvfb-run or PyGObject missing)"
fi

leftovers() {
  ! pgrep -af xvfb | grep -v pgrep | grep -q "$work" &&
    ! pgrep -af python3 | grep -v pgrep | grep -q "$work"
}
check "no leftover xvfb or python processes from this test" leftovers

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
