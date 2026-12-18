#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the Papirus-Dark default icon theme (demiArch #89):
#   - the icons module installs papirus-icon-theme and runs desktop_icons_setup, and both
#     desktop profiles (Standard and Tiling) include it;
#   - rofi names the Papirus-Dark icon theme;
#   - desktop_icons_setup, in a temporary HOME with a mocked gsettings and a fake /run/user:
#       (a) writes GTK 3 and GTK 4 settings.ini when there are none;
#       (b) adds the key to existing files that name no icon theme, keeping their other settings;
#       (c) leaves a file that already names an icon theme alone;
#       (d) sets gsettings icon-theme from the Adwaita default, once (marker), and never again;
#       (e) keeps a gsettings icon theme picked by hand;
#       (f) no session (headless, install, chroot) or no gsettings: exits 0, touches no
#           gsettings and writes no marker, so a later update tries again;
#       (g) a dry run says what it would do and changes nothing;
#       (h) a second run changes nothing (idempotent).
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$(( passed + 1 ))
  else printf '  FAIL  %s\n' "$name"; failed=$(( failed + 1 )); fi
}

# ─────────────────────────────────────────────────────────── the module and the profiles ──
module_ok() {
  local conf=$repo/packages/icons.conf
  grep -qx 'repo="papirus-icon-theme"' "$conf" &&
    grep -qx 'setup="desktop_icons_setup"' "$conf" &&
    grep -q '^title=' "$conf"
}
profiles_have_icons() {
  local p
  for p in standard tiling; do
    grep -qE '^modules=".*( |^")icons ' "$repo/desktops/$p/profile.conf" || return 1
  done
}
rofi_icon_theme() {
  grep -qE '^[[:space:]]*icon-theme:[[:space:]]*"Papirus-Dark";' "$repo/desktops/shared/rofi/config.rasi" &&
    grep -qE '^[[:space:]]*show-icons:[[:space:]]*true;' "$repo/desktops/shared/rofi/config.rasi"
}
login_leaves_icon_theme() {
  ! grep -q 'icon-theme' "$repo/desktops/shared/hypr/autostart.lua"
}
check "icons module: installs papirus-icon-theme and runs desktop_icons_setup" module_ok
check "profiles: Standard and Tiling both include the icons module" profiles_have_icons
check "rofi: config.rasi uses the Papirus-Dark icon theme and still shows icons" rofi_icon_theme
check "login: autostart does not reset the icon theme on every login" login_leaves_icon_theme

# ────────────────────────────────────────────────────────────────────── the setup step ──
uid=$(id -u)
mockbin=$work/bin
mkdir -p "$mockbin"
cat > "$mockbin/gsettings" <<'MOCK'
#!/usr/bin/env bash
echo "gsettings $*" >> "$MOCK_LOG"
case $1 in
  list-keys) [[ ${MOCK_NO_SCHEMA:-} ]] && exit 1; echo icon-theme; echo gtk-theme ;;
  get) printf "'%s'\n" "$(cat "$MOCK_VALUE")" ;;
  set) echo "$4" > "$MOCK_VALUE" ;;
esac
MOCK
chmod +x "$mockbin/gsettings"

# fresh: a new HOME, a fake session bus and gsettings on Adwaita.
fresh() {
  H=$work/home.$RANDOM$RANDOM
  mkdir -p "$H/.config" "$work/run/$uid"
  rm -f "$work/run/$uid/bus"
  python3 -c 'import socket, sys; s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])' "$work/run/$uid/bus"
  export MOCK_LOG=$H/gsettings.log MOCK_VALUE=$H/gsettings.value
  : > "$MOCK_LOG"; echo Adwaita > "$MOCK_VALUE"
  unset MOCK_NO_SCHEMA
}
no_session() { rm -f "$work/run/$uid/bus"; }

# setup [VAR=VALUE...]: run desktop_icons_setup as the account.
setup() {
  env PATH="$mockbin:$PATH" HOME="$H" USER="$(id -un)" DEMIARCH_ROOT="$repo" \
    DEMIARCH_RUN_USER_ROOT="$work/run" "$@" bash -c '
      source "$DEMIARCH_ROOT/lib/common.sh"
      source "$DEMIARCH_ROOT/lib/packages.sh"
      desktop_icons_setup' > "$H/out" 2>&1
}

gtk3() { printf '%s' "$H/.config/gtk-3.0/settings.ini"; }
gtk4() { printf '%s' "$H/.config/gtk-4.0/settings.ini"; }
marker() { printf '%s' "$H/.local/state/demiarch/icon-theme-default"; }
has_theme() { grep -qx 'gtk-icon-theme-name=Papirus-Dark' "$1"; }

writes_both() {
  fresh
  setup || return 1
  has_theme "$(gtk3)" && has_theme "$(gtk4)" &&
    grep -qx '\[Settings\]' "$(gtk3)" && grep -qx '\[Settings\]' "$(gtk4)"
}
check "setup: GTK 3 and GTK 4 settings.ini are written with Papirus-Dark" writes_both

adds_to_existing() {
  fresh
  mkdir -p "$H/.config/gtk-3.0" "$H/.config/gtk-4.0"
  printf '[Settings]\ngtk-font-name=Maple Mono 11\ngtk-application-prefer-dark-theme=1\n' > "$(gtk3)"
  printf 'gtk-cursor-theme-name=Adwaita\n' > "$(gtk4)"
  setup || return 1
  has_theme "$(gtk3)" && grep -qx 'gtk-font-name=Maple Mono 11' "$(gtk3)" &&
    grep -qx 'gtk-application-prefer-dark-theme=1' "$(gtk3)" &&
    [[ $(sed -n 2p "$(gtk3)") == gtk-icon-theme-name=Papirus-Dark ]] &&
    has_theme "$(gtk4)" && grep -qx 'gtk-cursor-theme-name=Adwaita' "$(gtk4)" &&
    grep -qx '\[Settings\]' "$(gtk4)"
}
check "setup: existing GTK settings keep their other keys and gain the icon theme" adds_to_existing

keeps_chosen_gtk() {
  fresh
  mkdir -p "$H/.config/gtk-3.0" "$H/.config/gtk-4.0"
  printf '[Settings]\ngtk-icon-theme-name = Adwaita\n' > "$(gtk3)"
  printf '[Settings]\nGTK-ICON-THEME-NAME=breeze-dark\n' > "$(gtk4)"
  cp "$(gtk3)" "$H/before3"; cp "$(gtk4)" "$H/before4"
  setup || return 1
  cmp -s "$(gtk3)" "$H/before3" && cmp -s "$(gtk4)" "$H/before4"
}
check "setup: a GTK icon theme picked by hand is left alone" keeps_chosen_gtk

linked_file_stays_link() {
  fresh
  mkdir -p "$H/.config/gtk-3.0" "$H/dots"
  printf '[Settings]\ngtk-font-name=x\n' > "$H/dots/gtk3.ini"
  ln -s "$H/dots/gtk3.ini" "$(gtk3)"
  setup || return 1
  [[ -L $(gtk3) ]] && has_theme "$H/dots/gtk3.ini"
}
check "setup: a linked settings.ini stays a link and its target gains the icon theme" linked_file_stays_link

gsettings_once() {
  fresh
  setup || return 1
  [[ $(cat "$MOCK_VALUE") == Papirus-Dark ]] && [[ -f $(marker) ]] || return 1
  # Changed by hand later: the next update does not put Papirus-Dark back.
  echo Adwaita > "$MOCK_VALUE"
  : > "$MOCK_LOG"
  setup || return 1
  [[ $(cat "$MOCK_VALUE") == Adwaita ]] && ! grep -q '^gsettings set' "$MOCK_LOG"
}
check "gsettings: Adwaita becomes Papirus-Dark once, and a later change stays" gsettings_once

gsettings_hand_picked() {
  fresh
  echo Papirus-Light > "$MOCK_VALUE"
  setup || return 1
  [[ $(cat "$MOCK_VALUE") == Papirus-Light ]] && ! grep -q '^gsettings set' "$MOCK_LOG" && [[ -f $(marker) ]]
}
check "gsettings: an icon theme picked by hand is kept" gsettings_hand_picked

no_session_waits() {
  local rc=0
  fresh; no_session
  setup || rc=$?
  (( rc == 0 )) && has_theme "$(gtk3)" && has_theme "$(gtk4)" &&
    [[ $(cat "$MOCK_VALUE") == Adwaita ]] && ! grep -q '^gsettings set' "$MOCK_LOG" && [[ ! -e $(marker) ]] || return 1
  # The next update, in a session, finishes the gsettings part.
  python3 -c 'import socket, sys; s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])' "$work/run/$uid/bus"
  setup || return 1
  [[ $(cat "$MOCK_VALUE") == Papirus-Dark ]] && [[ -f $(marker) ]]
}
check "headless: no session bus exits 0, writes the GTK files and leaves gsettings for later" no_session_waits

no_gsettings_ok() {
  local rc=0 nog=$work/nogsettings
  fresh
  mkdir -p "$nog"
  # A PATH without gsettings.
  local c p
  for c in bash env dirname readlink sha256sum mktemp install cat grep awk chmod mkdir id getent cut rm; do p=$(command -v $c) && ln -sf "$p" "$nog/$c"; done
  env PATH="$nog" HOME="$H" USER="$(id -un)" DEMIARCH_ROOT="$repo" DEMIARCH_RUN_USER_ROOT="$work/run" \
    /usr/bin/env bash -c '
      source "$DEMIARCH_ROOT/lib/common.sh"
      source "$DEMIARCH_ROOT/lib/packages.sh"
      command -v gsettings >/dev/null && exit 9
      desktop_icons_setup' > "$H/out" 2>&1 || rc=$?
  (( rc == 0 )) && has_theme "$(gtk3)" && [[ ! -e $(marker) ]]
}
check "no gsettings: exits 0 and still writes the GTK files" no_gsettings_ok

dry_run_changes_nothing() {
  fresh
  setup DEMIARCH_DRY_RUN=1 || return 1
  [[ ! -e $(gtk3) && ! -e $(gtk4) && ! -e $(marker) ]] &&
    [[ $(cat "$MOCK_VALUE") == Adwaita ]] && ! grep -q '^gsettings set' "$MOCK_LOG" &&
    grep -q 'would write .*gtk-3.0/settings.ini' "$H/out" &&
    grep -q 'would set the gsettings icon theme' "$H/out"
}
check "dry run: says what it would do and changes nothing" dry_run_changes_nothing

idempotent() {
  fresh
  mkdir -p "$H/.config/gtk-3.0"
  printf '[Settings]\ngtk-font-name=Maple Mono 11\n' > "$(gtk3)"
  setup || return 1
  cp "$(gtk3)" "$H/a3"; cp "$(gtk4)" "$H/a4"
  setup || return 1
  setup || return 1
  cmp -s "$(gtk3)" "$H/a3" && cmp -s "$(gtk4)" "$H/a4" &&
    [[ $(grep -c '^gtk-icon-theme-name=' "$(gtk3)") == 1 ]] &&
    [[ $(cat "$MOCK_VALUE") == Papirus-Dark ]] &&
    [[ $(grep -c '^gsettings set' "$MOCK_LOG") == 1 ]]
}
check "idempotent: running the setup again changes nothing" idempotent

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
