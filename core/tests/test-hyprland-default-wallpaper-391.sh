#!/usr/bin/env bash
# Regression tests for #391: Hyprland's built-in wallpaper/logo flashed at session startup,
# before swaybg or mpvpaper set the wallpaper. visuals.lua had disable_hyprland_logo = false,
# and force_default_wallpaper only chooses which built-in wallpaper is drawn, so the built-in
# one still showed. Now the logo is disabled and the background is the dark surface color.
#
# Loads the real session config (hyprland.lua and every layer it pulls in, for both desktop
# modes) under a stubbed hl, and checks the misc values as Hyprland ends up with them: each
# hl.config call sets single keys, later calls win. Also loads visuals.lua on its own.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
shared=$repo/desktops/shared/hypr

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }

command -v lua >/dev/null || { echo "lua is not installed"; exit 1; }

# setup_home MODE: lay out ~/.config/hypr the way the desktop profile links do.
setup_home() {
  local mode=$1 home=$work/$1
  rm -rf "$home"
  mkdir -p "$home/.config/hypr"
  cp "$shared"/*.lua "$home/.config/hypr/"
  cp "$repo/desktops/$mode/mode.lua" "$home/.config/hypr/mode.lua"
  printf '%s\n' '-- hardware layer generated on the machine' > "$home/.config/hypr/hardware.lua"
}

# run_lua HOME FILE: load FILE with a stubbed hl and print the final misc.* values.
run_lua() {
  HOME=$1 XDG_CONFIG_HOME=$1/.config XDG_STATE_HOME=$1/.local/state lua - "$2" <<'LUA'
local file = arg[1]
local misc = {}

local proxy
proxy = setmetatable({}, {
  __index = function() return proxy end,
  __call = function() return proxy end,
})

local function record(prefix, t)
  for k, v in pairs(t) do
    local key = prefix == "" and tostring(k) or prefix .. "." .. tostring(k)
    if type(v) == "table" then
      record(key, v)
    elseif key:match("^misc%.") then
      misc[key] = { value = v, kind = type(v) }
    end
  end
end

hl = setmetatable({
  config = function(c)
    if type(c) == "table" then record("", c) end
  end,
  on = function() end,
  get_config = function() return nil end,
  get_active_window = function() return nil end,
}, { __index = function() return proxy end })

local ok, err = pcall(dofile, file)
if not ok then
  io.stderr:write(tostring(err) .. "\n")
  os.exit(1)
end

local keys = {}
for k in pairs(misc) do keys[#keys + 1] = k end
table.sort(keys)
for _, k in ipairs(keys) do
  local e = misc[k]
  print(k .. "\t" .. e.kind .. "\t" .. tostring(e.value))
end
LUA
}

value_of() { awk -F '\t' -v k="$1" '$1 == k { print $2 " " $3 }' <<< "$2"; }

expect() {
  local label=$1 out=$2 key=$3 want=$4 got
  got=$(value_of "$key" "$out")
  if [[ $got == "$want" ]]; then ok "$label: $key is $want"; else bad "$label: $key is '$got', want '$want'"; fi
}

check_output() {
  local label=$1 out=$2
  expect "$label" "$out" misc.disable_hyprland_logo "boolean true"
  expect "$label" "$out" misc.disable_splash_rendering "boolean true"
  expect "$label" "$out" misc.force_default_wallpaper "number 0"
  # Hyprland 0.57.2 reads misc.background_color only from a color string (LuaConfigColor).
  expect "$label" "$out" misc.background_color "string rgba(131318ff)"
}

for mode in floating tiling; do
  setup_home "$mode"
  if out=$(run_lua "$work/$mode" "$work/$mode/.config/hypr/hyprland.lua" 2>"$work/$mode.err"); then
    check_output "session ($mode)" "$out"
  else
    bad "session ($mode): hyprland.lua failed to load: $(cat "$work/$mode.err")"
  fi
done

# visuals.lua alone, also with a matugen color file present (it only defines color globals).
setup_home floating
if out=$(run_lua "$work/floating" "$shared/visuals.lua" 2>"$work/visuals.err"); then
  check_output "visuals.lua" "$out"
else
  bad "visuals.lua failed to load: $(cat "$work/visuals.err")"
fi
mkdir -p "$work/floating/.config/hypr/matugen"
printf '%s\n' 'm_primary = "rgba(aabbccff)"' 'm_surface = "rgba(ffffffff)"' \
  > "$work/floating/.config/hypr/matugen/hyprland.lua"
if out=$(run_lua "$work/floating" "$work/floating/.config/hypr/hyprland.lua" 2>"$work/matugen.err"); then
  check_output "session with matugen colors" "$out"
else
  bad "session with matugen colors failed to load: $(cat "$work/matugen.err")"
fi

# No other Hyprland Lua layer in the repo turns the built-in logo back on.
others=$(grep -l 'disable_hyprland_logo' "$repo"/desktops/*/*.lua "$shared"/*.lua 2>/dev/null | grep -v '/visuals\.lua$' || true)
if [[ -z $others ]]; then ok "only visuals.lua sets disable_hyprland_logo"; else bad "other layers set disable_hyprland_logo: $others"; fi

echo "Passed: $passed, Failed: $failed"
(( failed == 0 ))
