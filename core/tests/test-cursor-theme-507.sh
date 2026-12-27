#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the cursor theme after the Google Dot cursor theme was retired (demiArch #507):
#   - no shipped config, package list, library, tool, installer, ISO file or doc names the
#     retired theme, apart from the upgrade cleanup in core/lib/desktop.sh that removes a copy
#     an earlier version downloaded;
#   - visuals.lua sets XCURSOR_THEME and HYPRCURSOR_THEME to Adwaita, and autostart.lua sets the
#     gsettings cursor theme to Adwaita, with no check for another theme;
#   - the hyprland module installs adwaita-cursors, so the Adwaita cursor theme is present;
#   - desktop_cursor_setup, in a temporary HOME:
#       (a) removes ~/.local/share/icons/GoogleDot-Black and ~/.icons/GoogleDot-Black left by an
#           earlier version, and keeps other cursor themes beside them;
#       (b) does nothing, and downloads nothing, when there is no such folder;
#       (c) a dry run says what it would remove and changes nothing;
#       (d) a second run changes nothing (idempotent).
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
root=$(dirname "$repo")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$(( passed + 1 ))
  else printf '  FAIL  %s\n' "$name"; failed=$(( failed + 1 )); fi
}

retired='google.?dot|ful1e5|google_dot'

# ─────────────────────────────────────────────────────────── nothing shipped names it ──
no_retired_references() {
  local hits
  hits=$(rg -i -n "$retired" --hidden -g '!.git' "$root" 2>/dev/null \
    | grep -v "^$repo/lib/desktop.sh:" \
    | grep -v "^$repo/tests/test-cursor-theme-507.sh:" || true)
  [[ -z $hits ]] || { printf '%s\n' "$hits"; return 1; }
}
check "no shipped file names the retired Google Dot cursor theme, except the upgrade cleanup" no_retired_references

cleanup_only_removes() {
  ! rg -n 'curl|tar ' "$repo/lib/desktop.sh" | rg -q 'cursor' &&
    ! rg -q 'Google_Cursor' "$root" --hidden -g '!.git' -g '!core/tests/test-cursor-theme-507.sh'
}
check "the upgrade cleanup downloads nothing" cleanup_only_removes

# ─────────────────────────────────────────────────────────────────── the fallback theme ──
visuals=$repo/desktops/shared/hypr/visuals.lua
autostart=$repo/desktops/shared/hypr/autostart.lua

visuals_adwaita() {
  grep -qx 'hl.env("XCURSOR_THEME", "Adwaita")' "$visuals" &&
    grep -qx 'hl.env("HYPRCURSOR_THEME", "Adwaita")' "$visuals" &&
    ! grep -q 'cursor_index' "$visuals"
}
check "visuals.lua: XCURSOR_THEME and HYPRCURSOR_THEME are Adwaita" visuals_adwaita

autostart_adwaita() {
  # cursor.sh apply sets the saved gsettings cursor theme, or Adwaita 24 by default; separate
  # Adwaita gsettings calls at login raced with it.
  grep -q 'cursor.sh apply' "$autostart" &&
    ! grep -q 'gsettings set org.gnome.desktop.interface cursor-theme' "$autostart"
}
check "autostart.lua: cursor.sh apply sets the gsettings cursor theme (Adwaita by default)" autostart_adwaita

fallback_installed() {
  grep -qE '^repo="(.* )?adwaita-cursors( .*)?"$' "$repo/packages/hyprland.conf"
}
check "hyprland module: installs adwaita-cursors, so the Adwaita cursor theme exists" fallback_installed

lua_loads() {
  command -v lua >/dev/null || return 0
  local home=$work/luahome
  mkdir -p "$home/.config/hypr"
  HOME=$home lua - "$visuals" <<'LUA'
local envs = {}
hl = setmetatable({
  env = function(k, v) envs[k] = v end,
}, { __index = function() return function() end end })
assert(loadfile(arg[1]))()
assert(envs.XCURSOR_THEME == "Adwaita", "XCURSOR_THEME is " .. tostring(envs.XCURSOR_THEME))
assert(envs.HYPRCURSOR_THEME == "Adwaita", "HYPRCURSOR_THEME is " .. tostring(envs.HYPRCURSOR_THEME))
LUA
}
check "visuals.lua loads and sets the Adwaita cursor theme" lua_loads

lua_syntax() {
  command -v luac >/dev/null || return 0
  luac -p "$visuals" && luac -p "$autostart"
}
check "visuals.lua and autostart.lua parse" lua_syntax

# ─────────────────────────────────────────────────────────────────── the upgrade cleanup ──
mockbin=$work/bin
mkdir -p "$mockbin"
cat > "$work/cursor-setup.sh" <<'SETUP'
source "$1/lib/common.sh"
source "$1/lib/desktop.sh"
desktop_cursor_setup
SETUP
cat > "$mockbin/curl" <<'MOCK'
#!/usr/bin/env bash
echo "curl $*" >> "$MOCK_LOG"
exit 1
MOCK
chmod +x "$mockbin/curl"

fresh() {
  H=$work/home.$RANDOM$RANDOM
  mkdir -p "$H"
  export MOCK_LOG=$H/curl.log
  : > "$MOCK_LOG"
}

# setup [VAR=VALUE...]: run desktop_cursor_setup as the account.
setup() {
  env PATH="$mockbin:$PATH" HOME="$H" USER="$(id -un)" "$@" \
    bash "$work/cursor-setup.sh" "$repo" > "$H/out" 2>&1
}

theme_dir() { mkdir -p "$1/cursors"; : > "$1/index.theme"; : > "$1/cursors/left_ptr"; }

removes_leftovers() {
  fresh
  theme_dir "$H/.local/share/icons/GoogleDot-Black"
  theme_dir "$H/.icons/GoogleDot-Black"
  theme_dir "$H/.local/share/icons/Mine"
  theme_dir "$H/.icons/Adwaita"
  setup || return 1
  [[ ! -e $H/.local/share/icons/GoogleDot-Black && ! -e $H/.icons/GoogleDot-Black ]] &&
    [[ -f $H/.local/share/icons/Mine/index.theme && -f $H/.icons/Adwaita/index.theme ]] &&
    [[ ! -s $MOCK_LOG ]]
}
check "cleanup: removes a GoogleDot-Black folder left in ~/.local/share/icons and ~/.icons, keeps other themes" removes_leftovers

removes_symlink() {
  fresh
  mkdir -p "$H/.local/share/icons" "$H/elsewhere"
  ln -s "$H/elsewhere" "$H/.local/share/icons/GoogleDot-Black"
  setup || return 1
  [[ ! -L $H/.local/share/icons/GoogleDot-Black && -d $H/elsewhere ]]
}
check "cleanup: a GoogleDot-Black symlink is removed without touching its target" removes_symlink

nothing_to_do() {
  fresh
  setup || return 1
  # Since #517 the setup also writes the generated demiarch cursor theme, quietly.
  [[ ! -s $MOCK_LOG && ! -s $H/out && -f $H/.local/share/icons/demiarch/index.theme ]] &&
    [[ ! -e $H/.local/share/icons/GoogleDot-Black ]]
}
check "cleanup: nothing to remove, nothing downloaded, nothing printed (writes the demiarch theme, #517)" nothing_to_do

dry_run() {
  fresh
  theme_dir "$H/.local/share/icons/GoogleDot-Black"
  setup DEMIARCH_DRY_RUN=1 || return 1
  [[ -f $H/.local/share/icons/GoogleDot-Black/index.theme ]] &&
    grep -q 'would remove' "$H/out" && [[ ! -s $MOCK_LOG ]]
}
check "cleanup: a dry run says what it would remove and changes nothing" dry_run

idempotent() {
  fresh
  theme_dir "$H/.local/share/icons/GoogleDot-Black"
  setup || return 1
  setup || return 1
  [[ ! -e $H/.local/share/icons/GoogleDot-Black && ! -s $H/out ]]
}
check "cleanup: a second run changes nothing" idempotent

printf '\nPassed: %d, Failed: %d\n' "$passed" "$failed"
(( failed == 0 ))
