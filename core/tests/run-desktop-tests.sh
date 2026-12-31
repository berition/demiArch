#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the module-first package helpers, the desktop profiles and the Hyprland hardware layer. No root, no
# pacman, no disk: it reads the saved machines in fixtures/ the same way the hardware tests do.
#
#   core/tests/run-desktop-tests.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_VIRT DEMIARCH_KEYMAP DEMIARCH_DRY_RUN
# The host's XDG dirs must not leak into checks that set their own HOME.
unset XDG_CONFIG_HOME XDG_STATE_HOME

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
fixtures=$tests_directory/fixtures
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failures=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failures=$(( failures + 1 )); fi
}

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"

# Every module file is readable and has the two keys the menu needs.
module_files_ok() {
  local name
  while read -r name; do
    [[ -n $(module_get "$name" title) && -n $(module_get "$name" description) ]] || return 1
  done < <(modules)
}

# Steam is the worked example: the file names no GPU vendor. Detection adds the libraries.
steam_file_ok() {
  [[ $(module_get steam multilib) == yes && $(module_get steam gpu32) == yes ]] || return 1
  # The module names Steam itself. The vendor libraries come from detection, not this file.
  [[ $(module_get steam repo) == steam ]]
}

steam_nvidia() {
  local packages
  packages=$(DEMIARCH_SYSROOT=$fixtures/nvidia-desktop/root DEMIARCH_VIRT=none module_repo_packages steam)
  [[ $packages == *steam* && $packages == *lib32-mesa* && $packages == *lib32-nvidia-utils* ]] \
    && [[ $packages != *lib32-vulkan* ]]
}

# LIB32_DRIVERS=no does not stop a module that asked for the 32-bit libraries.
steam_amd_even_when_lib32_off() {
  local packages
  packages=$(DEMIARCH_SYSROOT=$fixtures/amd-laptop/root DEMIARCH_VIRT=none module_repo_packages steam)
  [[ $packages == *lib32-mesa* && $packages == *lib32-vulkan-radeon* ]]
}

# Both desktops list real modules, and every link points at a file in core/desktops.
profiles_ok() {
  local name module pair
  for name in floating tiling; do
    desktop_profile_ready "$name" >/dev/null || return 1
    for module in $(desktop_profile_modules "$name"); do
      [[ -f $repo/packages/$module.conf ]] || return 1
    done
    for pair in $(desktop_profile_links "$name"); do
      [[ -f $repo/desktops/${pair%%:*} ]] || return 1
    done
  done
  ! desktop_profile_get shared title >/dev/null && ! desktop_profile_ready nosuch >/dev/null
}

# The entry file pulls in every small layer, each of them is linked, and the hardware layer
# is the one generated on the computer. No hyprlang .conf for Hyprland itself (Hyprland 0.57
# reads only Lua).
layers_ok() {
  local entry=$repo/desktops/shared/hypr/hyprland.lua layer name links
  for layer in hardware visuals input binds mode rules plugins autostart; do
    grep -q "^require(\"$layer\")" "$entry" || return 1
  done
  for name in floating tiling; do
    links=$(desktop_profile_links "$name")
    for layer in hyprland visuals input binds rules plugins autostart; do
      [[ " $links " == *":hypr/$layer.lua "* ]] || return 1
    done
    [[ " $links " == *" $name/mode.lua:hypr/mode.lua "* ]] || return 1
    [[ " $links " != *"hardware.lua"* ]] || return 1
  done
  [[ ! -e $repo/desktops/native ]] \
    && ! find "$repo/desktops" -name 'hyprland.conf' | grep -q .
}

# Floating is Windows-like, tiling is the keyboard-driven layout and keys.
modes_differ() {
  local common=$repo/desktops/shared/hypr/mode-common.lua
  local floating_only
  floating_only=$(sed -n '/^if mode == "floating" then$/,/^end$/p' "$common")
  grep -q 'demiarch_default_mode = "floating"' "$repo/desktops/floating/mode.lua" || return 1
  grep -q 'demiarch_default_mode = "tiling"' "$repo/desktops/tiling/mode.lua" || return 1
  # Only default-floating window rules live inside the mode branch (#172).
  grep -q 'float = true' <<< "$floating_only" && grep -q 'persistent_size = true' <<< "$floating_only" \
    && ! grep -q 'hl.bind' <<< "$floating_only" && ! grep -q 'if mode == "tiling"' "$common" \
    && grep -q 'layout = layout_settings.layout' "$common" && grep -q '^  layout = "dwindle",' "$common" && ! grep -q 'layout = "master"' "$common" && grep -q '"master:orientation"] = "center"' "$common" \
    && grep -q '"ALT + Tab"' "$common" && grep -q 'window.minimize' "$common" \
    && grep -q '"SUPER + H"' "$common"
}

# Games, Steam, dialogs and Picture-in-Picture have rules both desktops share.
# The terminal is special on the standard desktop: remembered sizes would open it huge.
# kitty (older installs) also remembers its own size, which its matugen template turns off.
# Ghostty is the terminal now: its demiArch settings never open it maximized and do not ask
# before closing, and Ctrl+C copies a selection, else interrupts.
terminal_does_not_remember_size() {
  grep -Eq '^remember_window_size[[:space:]]+no$' "$repo/desktops/shared/matugen/templates/kitty.conf" || return 1
  local ghostty=$repo/desktops/shared/ghostty/demiarch.conf
  grep -qx 'confirm-close-surface = false' "$ghostty" && grep -qx 'maximize = false' "$ghostty" \
    && grep -qx 'keybind = performable:ctrl+c=copy_to_clipboard' "$ghostty" \
    && grep -qx 'keybind = ctrl+v=paste_from_clipboard' "$ghostty" || return 1
  local rules=$repo/desktops/shared/hypr/rules.lua
  local common=$repo/desktops/shared/hypr/mode-common.lua
  sed -n '/^if mode == "floating" then$/,/^end$/p' "$common" | grep -q 'persistent_size = true' || return 1
  # One shared rule, for Ghostty and kitty, turns remembered sizes off and does not
  # float or size the window, so the tiling desktop still tiles it.
  awk '
    /hl.window_rule\(\{/ { buf = $0; block = 1; next }
    block { buf = buf "\n" $0 }
    block && /\}\)/ {
      if (buf ~ /class = "\^\(com\.mitchellh\.ghostty\|kitty\)\$"/) {
        found = 1
        if (buf ~ /persistent_size = false/ && buf !~ /float = true/ && buf !~ /size = \{/)
          ok = 1
      }
      block = 0
    }
    END { exit !(found && ok) }
  ' "$rules"
}

# Ghostty replaced kitty everywhere the desktop opens a terminal; kitty is no longer installed
# by either desktop, and the Ghostty classes are valid GTK application ids (they need a dot).
ghostty_is_the_terminal() {
  local name hits
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " == *" ghostty "* ]] || return 1
    [[ " $(desktop_profile_modules "$name") " != *" kitty "* ]] || return 1
  done
  [[ $(module_get screensaver repo) == *ghostty* && $(module_get screensaver repo) != *kitty* ]] || return 1
  grep -qF '"SUPER + T", hl.dsp.exec_cmd(hypr .. "app-open.sh --keybind terminal")' "$repo/desktops/shared/hypr/binds.lua" || return 1
  # shellcheck disable=SC2016  # a literal $, not an expansion
  grep -qF 'for candidate in "$terminal" ghostty kitty ' "$repo/desktops/shared/hypr/app-open.sh" || return 1
  hits=$(grep -l 'kitty --class\|exec kitty\|"kitty ' "$repo"/desktops/shared/hypr/*.sh \
    "$repo"/desktops/shared/waybar/updates.sh "$repo"/desktops/shared/hypr/*.lua 2>/dev/null || true)
  [[ -z $hits ]] || return 1
  grep -qF '"${_upd_terminal[@]}" --class=org.demiarch.float' "$repo/desktops/shared/waybar/updates.sh" \
    && grep -q 'class=org.demiarch.screensaver' "$repo/desktops/shared/hypr/screensaver.sh" \
    && grep -q 'org.demiarch.float' "$repo/desktops/shared/hypr/rules.lua" \
    && grep -q 'org.demiarch.screensaver' "$repo/desktops/shared/hypr/rules.lua" \
    && grep -q "output_path = '~/.config/ghostty/matugen'" "$repo/desktops/shared/matugen/config.toml" \
    && [[ -f $repo/desktops/shared/ghostty/matugen ]]
}

# On a fresh account the terminal setup writes a Ghostty config that reads both files, and a
# second run leaves the person's config alone.
ghostty_config_written_once() {
  local home=$work/ghostty-home
  mkdir -p "$home"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) desktop_terminal_setup >/dev/null ) || return 1
  grep -qx 'config-file = ?demiarch' "$home/.config/ghostty/config" \
    && grep -qx 'config-file = ?matugen' "$home/.config/ghostty/config" || return 1
  echo 'font-size = 13' >> "$home/.config/ghostty/config"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) desktop_terminal_setup >/dev/null ) || return 1
  grep -qx 'font-size = 13' "$home/.config/ghostty/config"
}

# The default apps a person can turn off: the installer's list and the apps page agree, and
# each one is a module both desktops install.
optional_apps_agree() {
  local app
  for app in $DEMIARCH_OPTIONAL_APPS ghostty; do
    grep -qE "^[[:space:]]*\"$app\|" "$repo/lib/app-choices.sh" || return 1
  done
  for app in btop nvim spotify vesktop steam; do
    [[ " $DEMIARCH_OPTIONAL_APPS " == *" $app "* ]] || return 1
    [[ " $(desktop_profile_modules floating) " == *" $app "* ]] || return 1
    [[ " $(desktop_profile_modules tiling) " == *" $app "* ]] || return 1
  done
  [[ " $(DEMIARCH_SKIP_APPS="spotify,vesktop" desktop_wanted_modules floating | tr '\n' ' ') " != *" spotify "* ]]
}

# Every matugen template in config.toml exists and is linked next to it.
matugen_templates_linked() {
  local name links
  links=$(module_get matugen links)
  for name in $(sed -n "s|^input_path = './templates/\(.*\)'$|\1|p" "$repo/desktops/shared/matugen/config.toml"); do
    [[ -f $repo/desktops/shared/matugen/templates/$name ]] || return 1
    [[ $links == *"templates/$name:~/.config/matugen/templates/$name"* ]] || return 1
  done
  grep -q "output_path = '~/.config/btop/themes/matugen.theme'" "$repo/desktops/shared/matugen/config.toml"
}

# Neovim: the bundled config on a fresh account, never over a config of the person's own.
nvim_config_copied_once() {
  local home=$work/nvim-home
  mkdir -p "$home"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_DESTDIR=$work/nvim-root \
    desktop_nvim_setup >/dev/null ) || return 1
  [[ -f $home/.config/nvim/init.lua && -f $home/.config/nvim/lazy-lock.json \
    && -f $home/.local/state/nvim/matugen-theme.lua ]] || return 1
  grep -q 'stdpath"state".."/matugen-theme.lua"' "$home/.config/nvim/lua/configs/matugen.lua" || return 1
  rm -rf "$home/.config/nvim"; mkdir -p "$home/.config/nvim"; echo mine > "$home/.config/nvim/init.lua"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_DESTDIR=$work/nvim-root \
    desktop_nvim_setup >/dev/null ) || return 1
  [[ $(< "$home/.config/nvim/init.lua") == mine && ! -e $home/.config/nvim/lua ]]
}

# Vesktop: the midnight theme is turned on once, added to settings Vesktop already has.
vesktop_theme_on_once() {
  local home=$work/vesktop-home s
  s=$home/.config/vesktop/settings/settings.json
  mkdir -p "${s%/*}"
  echo '{"enabledThemes": ["other.css"], "plugins": {}}' > "$s"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) desktop_vesktop_setup >/dev/null ) || return 1
  [[ $(jq -c '.enabledThemes' "$s") == '["midnight-discord.css","other.css"]' ]] || return 1
  [[ -f $home/.config/vesktop/themes/midnight-discord.css ]] || return 1
  echo '{"enabledThemes": []}' > "$s"   # switched off by the person: stays off
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) desktop_vesktop_setup >/dev/null ) || return 1
  [[ $(jq -c '.enabledThemes' "$s") == '[]' ]] && grep -q '^vesktop-bin  Vendicated ' "$repo/packages/aur-vetted.list"
}

# Vesktop: an install with an older theme file gets the release's file once, the old one kept
# as .bak; later runs leave matugen's colors alone, and a changed release file replaces it again.
vesktop_theme_refreshed() {
  local home=$work/vesktop-refresh t root=$work/vesktop-root
  t=$home/.config/vesktop/themes/midnight-discord.css
  mkdir -p "${t%/*}" "$root/desktops/shared/vesktop/themes"
  echo "old theme" > "$t"
  echo "release one" > "$root/desktops/shared/vesktop/themes/midnight-discord.css"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_ROOT=$root desktop_vesktop_setup >/dev/null ) || return 1
  [[ $(< "$t") == "release one" && $(< "$t.bak") == "old theme" ]] || return 1
  echo "matugen colors" > "$t"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_ROOT=$root desktop_vesktop_setup >/dev/null ) || return 1
  [[ $(< "$t") == "matugen colors" ]] || return 1
  echo "release two" > "$root/desktops/shared/vesktop/themes/midnight-discord.css"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_ROOT=$root desktop_vesktop_setup >/dev/null ) || return 1
  [[ $(< "$t") == "release two" && $(< "$t.bak") == "old theme" ]]
}

# demiArch never sets GTK_THEME: libadwaita ignores its colors when it is set.
no_gtk_theme_env() {
  ! grep -rIn 'GTK_THEME' "$repo/desktops" "$repo/lib" "$repo/tools" "$repo/bin" "$repo/packages" | grep -v '^[^:]*:[0-9]*:[[:space:]]*#'
}

# The GTK colors have somewhere to land: both GTK config folders exist after the colors setup.
gtk_folders_made() {
  local home=$work/gtk-home
  mkdir -p "$home"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) desktop_colors_setup >/dev/null ) || return 1
  [[ -d $home/.config/gtk-4.0 && -d $home/.config/gtk-3.0 ]] || return 1
  grep -q '^:root' "$repo/desktops/shared/matugen/templates/gtk.css" \
    && grep -q 'define-color accent_bg_color' "$repo/desktops/shared/matugen/templates/gtk.css"
}

# Clicking outside a native GTK menu closes it. Power and Settings are native GTK3 menus
# (demiarch_menu.py). Each opens its own fullscreen click-catcher backdrop (namespace
# demiarch-menu-backdrop), and a click on it cancels the menu.
menu_closes_on_outside_click() {
  local hypr=$repo/desktops/shared/hypr f
  for f in power.sh settings.sh; do
    grep -q 'demiarch_menu.py' "$hypr/$f" || return 1
  done
  grep -q '^MENU_BACKDROP_NAMESPACE = "demiarch-menu-backdrop"' "$hypr/demiarch_menu.py" || return 1
  grep -q 'win.connect("button-press-event", self._clicked)' "$hypr/demiarch_menu.py" || return 1
  grep -q 'self._backdrop = _MenuBackdrop(self.cancel, monitor=getattr(self, "_dim_monitor", None))' "$hypr/demiarch_menu.py" || return 1
  grep -q 'namespace = "^demiarch-menu-backdrop$"' "$hypr/rules.lua" || return 1
}

# The power menu is a rofi dmenu (closes on an outside click like the drawer), and it still
# runs the chosen action. wofi is gone from the scripts.
power_menu_is_rofi() {
  local bin=$work/power-bin rt=$work/power-rt
  mkdir -p "$bin" "$rt"
  printf '#!/bin/bash\necho "$*" > %q/menu-args\ncat > %q/menu-spec; echo "Sleep"\n' "$work" "$work" > "$bin/mock-menu"
  printf '#!/bin/bash\necho "$*" > %q/systemctl-args\n' "$work" > "$bin/systemctl"
  chmod +x "$bin/mock-menu" "$bin/systemctl"
  DEMIARCH_MENU_BIN=$bin/mock-menu PATH=$bin:$PATH XDG_RUNTIME_DIR=$rt bash "$repo/desktops/shared/hypr/power.sh" || return 1
  grep -q -- '--menu-id power --title Power --anchor center' "$work/menu-args" && [[ $(< "$work/systemctl-args") == suspend ]] || return 1
  grep -q '"Shut down"' "$work/menu-spec" && grep -q '"Sleep"' "$work/menu-spec" || return 1
  ! grep -R -E -q 'height:[[:space:]]*auto' "$repo/desktops" --include='*.rasi' --include='*.sh' || return 1
  # wofi is only named in demiarch-bar.py's taskbar ignore list, so stray wofi windows stay hidden.
  ! grep -Rnw wofi "$repo/desktops/shared/hypr" | grep -v 'demiarch-bar\.py:[0-9]*:TASKBAR_IGNORE_CLASSES = ' | grep -q .
}

# Fonts: Maple Mono NF is the monospace font everywhere (pinned official release zip), fontconfig names
# the standard font of each CJK language and emoji, and no old mono font or Cartograph is left.
fonts_are_maple_with_standards() {
  local conf=$repo/desktops/shared/fontconfig/60-demiarch-fonts.conf v
  [[ -z $(module_get fonts aur) && $(module_get fonts setup) == desktop_fonts_setup ]] || return 1
  [[ $(module_get fonts links) == *"desktops/shared/fontconfig/60-demiarch-fonts.conf:~/.config/fontconfig/conf.d/60-demiarch-fonts.conf"* ]] || return 1
  [[ -f $conf ]] && ! grep -q '^maplemono' "$repo/packages/aur-vetted.list" || return 1
  # Maple Mono NF comes from the official pinned release zip (v7.9), checksum included.
  grep -q '^DEMIARCH_MAPLE_VERSION=7.9$' "$repo/lib/apps.sh" || return 1
  grep -q '^DEMIARCH_MAPLE_SHA256=59098b87c895d871635d37680e88000ae2b2b25b55428195b228ec589e35fb89$' "$repo/lib/apps.sh" || return 1
  grep -q 'subframe7536/maple-font/releases/download/v$v/MapleMono-NF.zip' "$repo/lib/apps.sh" || return 1
  grep -q '<family>Maple Mono NF</family>' "$conf" || return 1
  for v in ja:JP ko:KR zh-cn:SC zh-tw:TC zh-hk:HK; do
    grep -A3 "<string>${v%%:*}</string></test>" "$conf" | grep -q "<string>Noto Sans CJK ${v##*:}</string>" || return 1
  done
  grep -q 'Noto Color Emoji' "$conf" && grep -q 'Noto Serif CJK JP' "$conf" && grep -q 'Noto Sans Arabic' "$conf" || return 1
  [[ $(module_get fonts repo) == *noto-fonts-cjk* && $(module_get fonts repo) == *noto-fonts-emoji* ]] || return 1
  grep -q '^font-family = Maple Mono NF$' "$repo/desktops/shared/ghostty/demiarch.conf" || return 1
  grep -q 'Maple Mono NF' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  ! grep -rIqi 'cartograph' "$repo/desktops" "$repo/packages" "$repo/lib" "$repo/tools" || return 1
  # JetBrainsMono Nerd Font is allowed only as the fallback right after Maple Mono NF in the bar CSS.
  ! grep -rIni 'jetbrains' "$repo/desktops" "$repo/packages" "$repo/lib" "$repo/tools" \
    | grep -v 'hypr/demiarch-bar\.py:[0-9]*:  font-family: "Maple Mono NF", "JetBrainsMono Nerd Font", ' \
    | grep -v 'hypr/demiarch-bar\.py:[0-9]*:.*"Maple Mono NF, JetBrainsMono Nerd Font, ' | grep -q .
}

# Window placement is on both installs now (one desktop, two modes): windowpos.py only moves
# floating windows, so it does nothing while everything is tiled. The module, link and start
# are there for both; the script's rules and a run against a fake Hyprland pass.
window_placement_both() {
  [[ " $(desktop_profile_modules floating) " == *" windowpos "* ]] || return 1
  [[ " $(desktop_profile_modules tiling) " == *" windowpos "* ]] || return 1
  [[ $(module_get windowpos links) == "desktops/shared/hypr/windowpos.py:~/.config/hypr/windowpos.py" ]] || return 1
  grep -q 'windowpos.py' "$repo/desktops/shared/hypr/mode-common.lua" || return 1
  ! grep -q 'windowpos' "$repo/desktops/shared/hypr/autostart.lua" || return 1
  [[ -x $repo/desktops/shared/hypr/windowpos.py ]] || return 1
  python3 "$tests_directory/test-windowpos.py" >/dev/null
}

# btop follows the wallpaper colors without a restart wrapper (#100): matugen's btop hook sends
# SIGUSR2, which makes btop reload its config and theme, the launcher entry starts btop itself,
# and the old demiarch-btop wrapper is gone from the toolbox.
btop_reloads_on_usr2() {
  local hook
  hook=$(sed -n "/^\[templates\.btop\]/,/^\[/s/^post_hook = '\(.*\)'$/\1/p" "$repo/desktops/shared/matugen/config.toml")
  [[ $hook == 'timeout 5 pkill -USR2 -x btop >/dev/null 2>&1 || true' ]] || return 1
  grep -qx 'Exec=ghostty --title=btop -e btop' "$repo/packages/btop/btop.desktop" || return 1
  [[ ! -e $repo/packages/btop/demiarch-btop ]] || return 1
  ! grep -rq 'demiarch-btop' "$repo/desktops/shared/matugen/config.toml" "$repo/packages/btop" "$repo/packages/btop.conf"
}

# Spicetify is pinned: a version, a SHA-256, and its own update check off at every start.
spicetify_pinned() {
  [[ $DEMIARCH_SPICETIFY_VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && $DEMIARCH_SPICETIFY_SHA256 =~ ^[0-9a-f]{64}$ ]] \
    && grep -q 'check_spicetify_update 0' "$repo/packages/spotify/demiarch-spotify" \
    && [[ $(module_get spotify repo) == *spotify-launcher* ]]
}

# Steam: Millennium and the skin are pinned with checksums, and demiarch-steam hooks Millennium
# in, copies the pinned skin into <Steam>/millennium/themes and the colors, and switches
# Millennium's updaters off. More cases are in test-steam.sh.
steam_millennium_pinned() {
  [[ $DEMIARCH_MILLENNIUM_VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && $DEMIARCH_MILLENNIUM_SHA256 =~ ^[0-9a-f]{64}$ \
    && $DEMIARCH_STEAM_SKIN_COMMIT =~ ^[0-9a-f]{40}$ && $DEMIARCH_STEAM_SKIN_SHA256 =~ ^[0-9a-f]{64}$ ]] || return 1
  [[ $(jq -r '.general.checkForMillenniumUpdates' "$repo/packages/steam/millennium-config.json") == false \
    && $(jq -r '.themes.activeTheme' "$repo/packages/steam/millennium-config.json") == Material-Theme ]] || return 1
  [[ $(module_get steam setup) == desktop_steam_setup ]]
}

steam_hooked_from_second_start() {
  local home=$work/steam-home mil=$work/millennium skin=$work/skin
  mkdir -p "$home/.local/share/Steam" "$mil" "$skin/css/main/colors" "$home/.config/millennium" "$home/.local/state/demiarch"
  touch "$mil/libmillennium_x86.so" "$mil/libmillennium_bootstrap_x86.so"
  echo v1 > "$skin/.demiarch-version"
  echo '{"general": {"checkForMillenniumUpdates": true}}' > "$home/.config/millennium/config.json"
  echo ':root { --x: 1; }' > "$home/.local/state/demiarch/steam-matugen.css"
  printf '#!/bin/sh\necho started >> %q/steam-runs\n' "$work" > "$work/fake-steam"; chmod +x "$work/fake-steam"
  run() { HOME=$home XDG_CONFIG_HOME='' XDG_STATE_HOME='' DEMIARCH_MILLENNIUM_DIR=$mil DEMIARCH_STEAM_SKIN_SOURCE=$skin \
    DEMIARCH_STEAM_BIN=$work/fake-steam PATH=/usr/bin:/bin "$repo/packages/steam/demiarch-steam"; }
  run || return 1
  [[ ! -e $home/.local/share/Steam/ubuntu12_32/libXtst.so.6 ]] || return 1   # first start: plain Steam
  mkdir -p "$home/.local/share/Steam/ubuntu12_32" "$home/.local/share/Steam/steamui"
  touch "$home/.local/share/Steam/ubuntu12_32/steamclient.so"
  run || return 1
  [[ $(readlink "$home/.local/share/Steam/ubuntu12_32/libXtst.so.6") == "$mil/libmillennium_bootstrap_x86.so" ]] || return 1
  [[ $(< "$home/.local/share/Steam/millennium/themes/Material-Theme/.demiarch-version") == v1 ]] || return 1
  grep -q -- '--x: 1' "$home/.local/share/Steam/millennium/themes/Material-Theme/css/main/colors/matugen.css" || return 1
  [[ $(jq -r '.general.checkForMillenniumUpdates' "$home/.config/millennium/config.json") == false ]] || return 1
  (( $(wc -l < "$work/steam-runs") == 2 ))
}

# Real graphics never get the virtual machine's software renderer, even when the virtualization
# answer says "vm" (as it once did inside the installer's chroot on a real NVIDIA desktop).
no_software_render_next_to_real_gpu() {
  local file=$work/hw-vm-nvidia.lua
  ( DEMIARCH_SYSROOT=$fixtures/nvidia-desktop/root DEMIARCH_VIRT=kvm DEMIARCH_KEYMAP=us \
    desktop_machine_text > "$file" ) || return 1
  ! grep -q 'LIBGL_ALWAYS_SOFTWARE\|WLR_NO_HARDWARE_CURSORS\|Virtual machine' "$file" || return 1
  grep -q 'LIBVA_DRIVER_NAME' "$file" || return 1
  ( DEMIARCH_SYSROOT=$fixtures/kvm-virtual-machine/root DEMIARCH_VIRT=kvm DEMIARCH_KEYMAP=us \
    desktop_machine_text > "$work/hw-vm.lua" ) || return 1
  grep -q 'LIBGL_ALWAYS_SOFTWARE' "$work/hw-vm.lua" \
    && grep -q 'systemd-detect-virt --vm' "$repo/lib/hardware.sh" \
    && grep -q 'DEMIARCH_VIRT="$HW_VIRTUALIZATION"' "$repo/lib/install-system.sh"
}

# An old hardware layer with the VM lines on a real NVIDIA desktop loses them (after a backup).
old_vm_block_dropped() {
  local home=$work/vm-home file
  file=$home/.config/hypr/hardware.lua
  mkdir -p "${file%/*}"
  printf -- '-- Hardware\nhl.env("LIBVA_DRIVER_NAME", "nvidia")\n\n-- Virtual machine: draw with the software renderer.\nhl.env("LIBGL_ALWAYS_SOFTWARE", "1")\nhl.env("WLR_NO_HARDWARE_CURSORS", "1")\n' > "$file"
  ( HOME=$home USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_SYSROOT=$fixtures/nvidia-desktop/root \
    DEMIARCH_VIRT=none desktop_machine_drop_vm_block "$file" >/dev/null ) || return 1
  ! grep -q 'LIBGL_ALWAYS_SOFTWARE\|Virtual machine' "$file" && grep -q 'LIBVA_DRIVER_NAME' "$file" \
    && [[ -n $(find "$home/.local/state/demiarch/backups" -name 'hardware.lua.demiarch-tmp' 2>/dev/null) ]]
}

# Root steps in the tests: sudo and systemctl are stubs.
root_stubs() {
  mkdir -p "$work/stubs"
  printf '#!/bin/sh\nexec "$@"\n' > "$work/stubs/sudo"
  printf '#!/bin/sh\necho "systemctl $*" >> %q/systemctl.log\n[ "$1" = is-enabled ] && echo disabled\nexit 0\n' "$work" > "$work/stubs/systemctl"
  chmod +x "$work/stubs/sudo" "$work/stubs/systemctl"
}

# NVIDIA: video memory kept over suspend, and the three sleep services on.
nvidia_sleep_set_up() {
  root_stubs
  local dest=$work/nv-root
  mkdir -p "$dest/usr/lib/modprobe.d"
  ( PATH=$work/stubs:$PATH DEMIARCH_DESTDIR=$dest DEMIARCH_SYSROOT=$fixtures/nvidia-desktop/root \
    DEMIARCH_VIRT=none desktop_nvidia_modeset >/dev/null && \
    PATH=$work/stubs:$PATH DEMIARCH_SYSROOT=$fixtures/nvidia-desktop/root DEMIARCH_VIRT=none \
    desktop_nvidia_sleep >/dev/null ) || return 1
  grep -qx 'options nvidia NVreg_PreserveVideoMemoryAllocations=1 NVreg_TemporaryFilePath=/var/tmp' \
    "$dest/etc/modprobe.d/nvidia-demiarch.conf" || return 1
  local s; for s in nvidia-suspend nvidia-resume nvidia-hibernate; do
    grep -qx "systemctl enable $s.service" "$work/systemctl.log" || return 1
  done
  # The driver package sets it already: not written twice.
  rm -rf "${dest:?}/etc"; echo 'options nvidia NVreg_PreserveVideoMemoryAllocations=1' > "$dest/usr/lib/modprobe.d/nvidia-sleep.conf"
  ( PATH=$work/stubs:$PATH DEMIARCH_DESTDIR=$dest DEMIARCH_SYSROOT=$fixtures/nvidia-desktop/root \
    DEMIARCH_VIRT=none desktop_nvidia_modeset >/dev/null ) || return 1
  ! grep -q PreserveVideoMemory "$dest/etc/modprobe.d/nvidia-demiarch.conf"
}

# AMD processors: iommu=pt on the kernel line, at install and through converge, once.
amd_iommu_pt() {
  root_stubs
  [[ $(HW_CPU_VENDOR=amd kernel_cmdline_extra) == ' iommu=pt' && -z $(HW_CPU_VENDOR=intel kernel_cmdline_extra) ]] || return 1
  grep -q 'rootflags=subvol=@ rw$KERNEL_EXTRA' "$repo/lib/install-system.sh" || return 1
  local dest=$work/limine-root i
  mkdir -p "$dest/boot"
  printf 'timeout: 5\n\n/Arch Linux\n    protocol: linux\n    cmdline: root=UUID=x rootflags=subvol=@ rw\n    module_path: boot():/initramfs-linux.img\n\n/Arch Linux (LTS fallback)\n    protocol: linux\n    cmdline: root=UUID=x rootflags=subvol=@ rw\n    module_path: boot():/initramfs-linux-lts.img\n' > "$dest/boot/limine.conf"
  for i in 1 2; do
    PATH=$work/stubs:$PATH DEMIARCH_ROOT=$repo DEMIARCH_DESTDIR=$dest DEMIARCH_SYSROOT=$fixtures/amd-desktop/root \
      DEMIARCH_VIRT=none DEMIARCH_USER=$(id -un) HOME=$work/limine-home bash "$repo/converge.d/30-kernel-options.sh" >/dev/null || return 1
  done
  # Both entries, the main kernel and the LTS fallback, get the option exactly once.
  [[ $(grep -cx '    cmdline: root=UUID=x rootflags=subvol=@ rw iommu=pt' "$dest/boot/limine.conf") == 2 ]] || return 1
  grep -qx '/Arch Linux (LTS fallback)' "$dest/boot/limine.conf" || return 1
  grep -qx '    module_path: boot():/initramfs-linux-lts.img' "$dest/boot/limine.conf" || return 1
  # A third run changes nothing.
  cp "$dest/boot/limine.conf" "$work/limine.before"
  PATH=$work/stubs:$PATH DEMIARCH_ROOT=$repo DEMIARCH_DESTDIR=$dest DEMIARCH_SYSROOT=$fixtures/amd-desktop/root \
    DEMIARCH_VIRT=none DEMIARCH_USER=$(id -un) HOME=$work/limine-home bash "$repo/converge.d/30-kernel-options.sh" >/dev/null || return 1
  cmp -s "$work/limine.before" "$dest/boot/limine.conf"
}

# The default keys (psyland/keybinds.lua) that fit demiArch's apps, on both desktops.
keys_shared() {
  local b=$repo/desktops/shared/hypr/binds.lua key
  local common=$repo/desktops/shared/hypr/mode-common.lua
  for key in '"SUPER + T", hl.dsp.exec_cmd(hypr .. "app-open.sh --keybind terminal"' '"SUPER + B", hl.dsp.exec_cmd(hypr .. "app-open.sh --keybind browser"' \
      '"SUPER + W", hl.dsp.exec_cmd(hypr .. "app-open.sh --keybind browser"' '"SUPER + SHIFT + B", hl.dsp.exec_cmd(hypr .. "bar.sh toggle")' \
      '"SUPER + G", hl.dsp.exec_cmd("grok-bot")' '"SUPER + Q", hl.dsp.window.close()' '"SUPER + ALT + S"' '"SUPER + ALT + B"' \
      '"SUPER + F" .. i, hl.dsp.window.move'; do
    grep -qF "$key" "$b" || return 1
  done
  grep -q 'input = { sensitivity = sensitivity }' "$b" || return 1
  for key in '"SUPER + V", hl.dsp.window.float' '"SUPER + M", hl.dsp.layout("addmaster")' \
      '"SUPER + CTRL + M", hl.dsp.layout("removemaster")' '"SUPER + H", function() focus_dir_and_warp("l")' \
      '"SUPER + SHIFT + left", hl.dsp.window.swap' '"SUPER + CTRL + L", hl.dsp.window.resize'; do
    grep -qF "$key" "$common" || return 1
  done
  grep -q 'Super + scroll' "$repo/desktops/floating/cheatsheet.txt" && grep -q 'Super + scroll' "$repo/desktops/tiling/cheatsheet.txt"
}

# Floating mode uses the same Super+H/J/K/L focus keys as Tiling (#170). Lock needs a second
# modifier: Super+Shift+L in Floating, Super+Alt+L in Tiling. Super+L is focus right in both.
# Floating keeps cursor.no_warps so taskbar clicks, Alt+Tab and other focus changes leave the
# pointer; Super+H/J/K/L still move the cursor to the focused window (#168).
standard_focus_and_lock_keys() {
  local common=$repo/desktops/shared/hypr/mode-common.lua
  local alt_tab
  grep -q 'no_warps = true' "$common" || return 1
  grep -q 'local function focus_dir_and_warp(direction)' "$common" || return 1
  grep -q 'hl.dsp.focus({ direction = direction })' "$common" || return 1
  grep -q 'hl.get_active_window()' "$common" || return 1
  grep -q 'hl.dsp.cursor.move' "$common" || return 1
  grep -qF 'hl.bind("SUPER + H", function() focus_dir_and_warp("l") end)' "$common" || return 1
  grep -qF 'hl.bind("SUPER + J", function() focus_dir_and_warp("d") end)' "$common" || return 1
  grep -qF 'hl.bind("SUPER + K", function() focus_dir_and_warp("u") end)' "$common" || return 1
  grep -qF 'hl.bind("SUPER + L", function() focus_dir_and_warp("r") end)' "$common" || return 1
  grep -qF '"SUPER + SHIFT + L", hl.dsp.exec_cmd("loginctl lock-session")' "$common" || return 1
  grep -qF '"SUPER + ALT + L", hl.dsp.exec_cmd("loginctl lock-session")' "$common" || return 1
  ! grep -qF '"SUPER + L", hl.dsp.exec_cmd("loginctl lock-session")' "$common" || return 1
  alt_tab=$(awk '/hl.bind\("ALT \+ Tab"/,/^end\)/' "$common")
  grep -q 'cycle_next' <<< "$alt_tab" || return 1
  ! grep -q 'cursor.move' <<< "$alt_tab" || return 1
  for d in floating tiling; do
    grep -q 'Super + H/J/K/L    focus left / down / up / right' "$repo/desktops/$d/cheatsheet.txt" || return 1
    grep -q 'Super + Shift + L  lock the screen (Super + Alt + L too)' "$repo/desktops/$d/cheatsheet.txt" || return 1
    ! grep -q 'Super + L          lock the screen' "$repo/desktops/$d/cheatsheet.txt" || return 1
  done
}

# The loading screen: first in autostart, both desktops install it, it can be turned off, it
# fades when the desktop is ready or after the timeout, and ends by itself when its overlay does.
loading_stubs() {
  local s=$work/load-stubs
  mkdir -p "$s"
  printf '#!/bin/bash\n[ -e %q/not-ready ] && exit 1\nexit 0\n' "$work" > "$s/pgrep"
  printf '#!/bin/bash\n[ -e %q/not-ready ] || echo org.kde.StatusNotifierWatcher\n' "$work" > "$s/busctl"
  printf '#!/bin/bash\n' > "$s/hyprctl"
  # The overlay: ends on SIGUSR1 (logging it), or by itself when asked to ("self-ends" file).
  printf '#!/bin/bash\ntrap "echo usr1 >> %q/overlay; exit 0" USR1\n[ -e %q/self-ends ] && exit 0\nwhile :; do sleep 0.05; done\n' "$work" "$work" > "$s/python3"
  printf '#!/bin/bash\nexit 0\n' > "$s/swaync-client"  # never touch a real swaync (#358)
  chmod +x "$s"/*
}
loading_run() {  # loading_run [seconds]: run "loading.sh start" with a short timeout
  HOME=$work/load-home XDG_CONFIG_HOME=$work/load-home/.config XDG_RUNTIME_DIR=$work XDG_STATE_HOME=$work/load-state DEMIARCH_LOADING_TIMEOUT=${1:-2} \
    PATH=$work/load-stubs:$PATH timeout 20 "$repo/desktops/shared/hypr/loading.sh" start
}
loading_screen_works() {
  local start
  loading_stubs
  rm -f "$work/overlay" "$work/not-ready" "$work/self-ends"; mkdir -p "$work/load-home/.config/hypr"
  rm -f "$work/load-home/.config/hypr/loading.disable"
  # ready at once: the overlay is told to fade, quickly
  start=$(date +%s%N); loading_run 5 || return 1
  grep -qx usr1 "$work/overlay" && (( ($(date +%s%N) - start) < 3000000000 )) || return 1
  # never ready: it still fades, after the timeout, not before
  rm -f "$work/overlay"; : > "$work/not-ready"; start=$(date +%s%N); loading_run 2 || return 1
  grep -qx usr1 "$work/overlay" && (( ($(date +%s%N) - start) >= 1900000000 )) || return 1
  # the overlay ends by itself (a key, a click): nothing is signalled, the script returns at once
  rm -f "$work/overlay"; : > "$work/self-ends"; start=$(date +%s%N); loading_run 5 || return 1
  [[ ! -e $work/overlay ]] && (( ($(date +%s%N) - start) < 2000000000 )) || return 1
  # off: it never starts; on: it does again
  rm -f "$work/self-ends" "$work/not-ready"
  HOME=$work/load-home XDG_CONFIG_HOME=$work/load-home/.config "$repo/desktops/shared/hypr/loading.sh" off >/dev/null
  [[ -e $work/load-home/.config/hypr/loading.disable ]] || return 1
  loading_run 5 || return 1
  [[ ! -e $work/overlay ]] || return 1
  HOME=$work/load-home XDG_CONFIG_HOME=$work/load-home/.config "$repo/desktops/shared/hypr/loading.sh" on >/dev/null
  DEMIARCH_LOADING=0 loading_run 5 || return 1
  [[ ! -e $work/overlay ]]
}

# Wobbly windows with the chosen settings: on, with these numbers, and tiled windows don't.
wobbly_windows_enabled() {
  local f=$repo/desktops/shared/hypr
  grep -qF 'wobble = { enabled = true, intensity = 0.8, stiffness = 300, damping = 30, mesh = 20 },' "$f/visuals.lua" \
    && grep -qF 'hl.window_rule({ match = { float = false }, no_wobble = true })' "$f/rules.lua"
}

# No front-end app opens at login: Grok Bot is not started by autostart, and the plugins login
# step never opens a terminal. The shared autostart.lua is a managed link, so converge on an
# existing install replaces it too.
no_gui_app_at_login() {
  local f=$repo/desktops/shared/hypr
  ! grep -q 'grok-bot' "$f/autostart.lua" || return 1
  ! sed -n '/^login() {/,/^}/p' "$f/plugins.sh" | grep -q 'ghostty' || return 1
  for d in floating tiling; do
    grep -q 'shared/hypr/autostart.lua:hypr/autostart.lua' "$repo/desktops/$d/profile.conf" || return 1
  done
}

loading_screen_wired() {
  local name auto=$repo/desktops/shared/hypr/autostart.lua py=$repo/desktops/shared/hypr/loading.py
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " == *" loading "* ]] || return 1
  done
  # first thing started after hyprland.start
  [[ $(sed -n '/hl.on("hyprland.start"/,$p' "$auto" | grep -m1 'hl.exec_cmd' ) == *loading.sh\ start* ]] || return 1
  [[ $(module_get loading repo) == *gtk-layer-shell* && -z $(module_get loading aur) ]] || return 1
  python3 -m py_compile "$py" && rm -rf "$repo/desktops/shared/hypr/__pycache__"
  # a way out: Esc or any key, a click, signals, and a hard timeout of its own
  grep -q 'key-press-event' "$py" && grep -q 'button-press-event' "$py" && grep -q 'HARD_TIMEOUT_MS' "$py" \
    && grep -q 'SIGTERM' "$py" && grep -q 'demiArch' "$py"
}

# The system calls itself demiArch in /etc/os-release, with ID still lowercase arch; a file of the
# account's own is left alone; Arch's changes are followed. PRETTY_NAME carries the version and
# the release codename, "demiArch <version> (<Codename>)", with VERSION_ID and a lowercase
# VERSION_CODENAME beside it.
os_release_is_demiarch() {
  as_root() { "$@"; }  # no real sudo in tests
  local d=$work/osr version
  version=$(demiarch_version)
  mkdir -p "$d/usr/lib" "$d/etc"
  printf 'NAME="Arch Linux"\nPRETTY_NAME="Arch Linux"\nID=arch\nBUILD_ID=rolling\n' > "$d/usr/lib/os-release"
  ln -s ../usr/lib/os-release "$d/etc/os-release"
  ( DEMIARCH_DESTDIR=$d desktop_os_release >/dev/null ) || return 1
  [[ ! -L $d/etc/os-release ]] && grep -qx 'NAME="demiArch"' "$d/etc/os-release" \
    && grep -qx "PRETTY_NAME=\"demiArch $version ($(cat "$repo/CODENAME"))\"" "$d/etc/os-release" \
    && grep -qx "VERSION_ID=\"$version\"" "$d/etc/os-release" \
    && grep -qx 'VERSION_CODENAME="munitus"' "$d/etc/os-release" \
    && grep -qx 'ID=arch' "$d/etc/os-release" && grep -qx 'BUILD_ID=rolling' "$d/etc/os-release" || return 1
  grep -q '^ID=[a-z]*$' "$d/etc/os-release" || return 1
  printf 'NAME="Arch Linux"\nPRETTY_NAME="Arch Linux"\nID=arch\nBUILD_ID=2027\n' > "$d/usr/lib/os-release"
  ( DEMIARCH_DESTDIR=$d desktop_os_release >/dev/null ) || return 1
  grep -qx 'BUILD_ID=2027' "$d/etc/os-release" || return 1
  grep -qx "PRETTY_NAME=\"demiArch $version (Munitus)\"" "$d/etc/os-release" || return 1
  rm "$d/etc/os-release"; echo 'NAME="mine"' > "$d/etc/os-release"
  ( DEMIARCH_DESTDIR=$d desktop_os_release >/dev/null ) || return 1
  [[ $(< "$d/etc/os-release") == 'NAME="mine"' ]] && grep -qx 'NAME="demiArch"' "$repo/../iso/overlay/airootfs/etc/os-release" \
    && grep -qx 'ID=arch' "$repo/../iso/overlay/airootfs/etc/os-release"
}

# core/CODENAME is Munitus, and demiarch_codename() reads it trimmed, or empty when it is missing.
codename_is_read() {
  local root=$work/coderoot
  [[ $(< "$repo/CODENAME") == Munitus ]] || return 1
  [[ $(demiarch_codename) == Munitus ]] || return 1
  rm -rf "$root"; mkdir -p "$root"
  [[ -z $(DEMIARCH_ROOT=$root demiarch_codename) ]] || return 1
  printf '  CalVer Name \r\n' > "$root/CODENAME"
  [[ $(DEMIARCH_ROOT=$root demiarch_codename) == 'CalVer Name' ]] || return 1
  : > "$root/CODENAME"
  [[ -z $(DEMIARCH_ROOT=$root demiarch_codename) ]]
}

# os-release fallbacks: without a codename PRETTY_NAME is "demiArch <version>" and there is no
# VERSION_CODENAME; with an unknown version it is just "demiArch". Existing VERSION_ID and
# VERSION_CODENAME lines are replaced, not doubled, and other Arch fields stay.
os_release_codename_fallbacks() {
  as_root() { "$@"; }  # no real sudo in tests
  local d=$work/osrf root=$work/osrf-root
  rm -rf "$d" "$root"; mkdir -p "$d/usr/lib" "$d/etc" "$root"
  printf 'NAME="Arch Linux"\nPRETTY_NAME="Arch Linux"\nID=arch\nVERSION_ID="old"\nVERSION_CODENAME=archlinux\nHOME_URL="https://archlinux.org/"\n' > "$d/usr/lib/os-release"
  echo 0.1.22 > "$root/VERSION"; cp "$repo/CODENAME" "$root/CODENAME"
  ( DEMIARCH_ROOT=$root DEMIARCH_DESTDIR=$d desktop_os_release >/dev/null ) || return 1
  grep -qx 'PRETTY_NAME="demiArch 0.1.22 (Munitus)"' "$d/etc/os-release" || return 1
  [[ $(grep -c '^VERSION_ID=' "$d/etc/os-release") == 1 ]] && grep -qx 'VERSION_ID="0.1.22"' "$d/etc/os-release" || return 1
  [[ $(grep -c '^VERSION_CODENAME=' "$d/etc/os-release") == 1 ]] && grep -qx 'VERSION_CODENAME="munitus"' "$d/etc/os-release" || return 1
  grep -qx 'HOME_URL="https://github.com/berition/demiArch"' "$d/etc/os-release" && grep -qx 'ID=arch' "$d/etc/os-release" || return 1
  # Running again changes nothing.
  cp "$d/etc/os-release" "$d/first"
  ( DEMIARCH_ROOT=$root DEMIARCH_DESTDIR=$d desktop_os_release >/dev/null ) || return 1
  cmp -s "$d/first" "$d/etc/os-release" || return 1
  # No codename.
  rm "$root/CODENAME" "$d/etc/os-release"
  ( DEMIARCH_ROOT=$root DEMIARCH_DESTDIR=$d desktop_os_release >/dev/null ) || return 1
  grep -qx 'PRETTY_NAME="demiArch 0.1.22"' "$d/etc/os-release" || return 1
  grep -qx 'VERSION_ID="0.1.22"' "$d/etc/os-release" || return 1
  ! grep -q '^VERSION_CODENAME=' "$d/etc/os-release" || return 1
  # Unknown version.
  rm "$root/VERSION" "$d/etc/os-release"; cp "$repo/CODENAME" "$root/CODENAME"
  ( DEMIARCH_ROOT=$root DEMIARCH_DESTDIR=$d desktop_os_release >/dev/null ) || return 1
  grep -qx 'PRETTY_NAME="demiArch"' "$d/etc/os-release" && grep -qx 'VERSION_CODENAME="munitus"' "$d/etc/os-release"
}

# No user-facing text still says Demiarch: the brand is demiArch; only URLs, the lowercase command,
# files and packages keep the old spelling (and archive folder names GitHub gives the repo).
# Every GitHub URL uses the new repo name (URLs are case-insensitive, so old installs still work).
repo_urls_are_demiarch() {
  ! grep -rIn 'PSYberition/Demiarch' "$repo/.." --exclude-dir=.git --exclude-dir=fixtures \
    | grep -v 'run-desktop-tests.sh' | grep -q . \
    && grep -q 'berition/demiArch' "$repo/lib/state.sh"
}

brand_is_demiarch() {
  local matches
  matches=$(grep -rIn 'Demiarch' "$repo/.." --exclude-dir=.git --exclude-dir=fixtures \
      --exclude-dir=__pycache__ \
    | grep -vE '^.*/core/tests/run-desktop-tests\.sh:' \
    | grep -vE 'Demiarch-([0-9]+\.[0-9]+\.[0-9]+|%s|\$\{pinned_release#v\}|X\.Y\.Z)\.tar\.gz(\.sha256)?' \
    | grep -vE '^.*/core/tests/[^:]+:[0-9]+:.*Demiarch-(test|9\.9\.9|staging)(/|\.tar\.gz|,|"$|$)' \
    | grep -vE '^.*/(core/packages/nvim/config/lua/configs/chrome\.lua|core/tests/test-nvim-mode-573\.py):[0-9]+:.*Demiarch(Status|StatusMuted|StatusHint|ModeStandard|ModeVim|Modified|Tab|TabSel|TabModified|TabClose|TabSelClose)([^A-Za-z0-9_]|$)' \
    || true)
  [[ -z $matches ]]
}

rules_cover_everyday_apps() {
  local rules=$repo/desktops/shared/hypr/rules.lua visuals=$repo/desktops/shared/hypr/visuals.lua
  grep -q 'steam_app_' "$rules" && grep -q 'gamescope' "$rules" && grep -q 'immediate = true' "$rules" \
    && grep -q 'idle_inhibit = "fullscreen"' "$rules" && grep -q 'Friends List' "$rules" \
    && grep -q 'modal = true' "$rules" && grep -q 'xdg-desktop-portal-gtk' "$rules" \
    && grep -q 'polkit' "$rules" && grep -q 'Picture-in-Picture' "$rules" \
    && grep -q 'pin = true' "$rules" && grep -q 'force_zero_scaling = true' "$visuals" \
    && grep -q 'allow_tearing = true' "$visuals"
}

machine_nvidia() {
  local file=$work/nvidia.lua
  DEMIARCH_SYSROOT=$fixtures/nvidia-desktop/root DEMIARCH_VIRT=none DEMIARCH_KEYMAP=us \
    desktop_machine_text > "$file"
  grep -q 'LIBVA_DRIVER_NAME' "$file" && grep -q '"nvidia"' "$file" \
    && grep -q 'NVD_BACKEND' "$file" \
    && grep -q 'DP-1' "$file" && grep -q 'DP-2' "$file" \
    && [[ $(grep -c 'mode = "preferred"' "$file") == 2 ]] \
    && grep -q 'auto-right' "$file" \
    && ! grep -q 'LIBGL_ALWAYS_SOFTWARE' "$file"
}

machine_virtual() {
  local file=$work/kvm.lua
  DEMIARCH_SYSROOT=$fixtures/kvm-virtual-machine/root DEMIARCH_VIRT=kvm DEMIARCH_KEYMAP=us \
    desktop_machine_text > "$file"
  grep -q 'LIBGL_ALWAYS_SOFTWARE' "$file" && ! grep -q 'LIBVA_DRIVER_NAME' "$file"
}

machine_laptop_touchpad() {
  local file=$work/laptop.lua
  DEMIARCH_SYSROOT=$fixtures/amd-laptop/root DEMIARCH_VIRT=none DEMIARCH_KEYMAP=de \
    desktop_machine_text > "$file"
  grep -q 'keymap = "de"' "$file" && grep -q 'natural_scroll = true' "$file" \
    && grep -q 'eDP-1' "$file"
}

# A plain name is not turned into a module, and a module name is not treated as a plain package.
names_dispatch() {
  [[ -f $repo/packages/steam.conf && ! -f $repo/packages/vim.conf ]]
}

# Waybar and swaync replaced the AUR HyprPanel. A desktop module may use the AUR only for
# packages on the vetted list.
waybar_replaces_hyprpanel() {
  local name module pkg
  for name in floating tiling; do
    modules=$(desktop_profile_modules "$name")
    [[ " $modules " == *" waybar "* && " $modules " == *" swaync "* ]] || return 1
    [[ $modules != *hyprpanel* ]] || return 1
    for module in $modules; do
      for pkg in $(module_get "$module" aur); do
        aur_vetted_maintainer "$pkg" >/dev/null || return 1
      done
    done
  done
  [[ ! -f $repo/packages/hyprpanel.conf ]] || return 1
  [[ $(module_get waybar repo) == *gtk-layer-shell* && $(module_get swaync repo) == swaync ]] || return 1
  [[ $(module_get bluetooth repo) != *blueman* ]] || return 1
  ! grep -Rqs 'hyprpanel\|HyprPanel' "$repo/desktops" "$repo/packages" "$repo/lib/desktop.sh" \
    || return 1
  grep -q 'bar.sh start' "$repo/desktops/shared/hypr/autostart.lua" \
    && grep -q 'notifications.sh start' "$repo/desktops/shared/hypr/autostart.lua" \
    && grep -q '"SUPER + SHIFT + B".*bar.sh toggle' "$repo/desktops/shared/hypr/binds.lua" \
    && grep -q '"SUPER + B".*app-open.sh --keybind browser' "$repo/desktops/shared/hypr/binds.lua" \
    && grep -q 'signal_bar USR1' "$repo/desktops/shared/hypr/bar.sh" \
    && grep -q 'bar.hide' "$repo/desktops/shared/hypr/bar.sh" \
    && [[ -x $repo/desktops/shared/hypr/bar.sh && -x $repo/desktops/shared/hypr/power.sh ]] \
    && grep -q 'Super + Shift + B  hide or show the bars' "$repo/desktops/tiling/cheatsheet.txt" \
    && grep -q 'Super + Shift + B  hide or show the bars' "$repo/desktops/floating/cheatsheet.txt"
}

# The bar is demiarch-bar (#278): six panels both modes share, top left dA settings + window
# title + global app menu, top centre date and time cards, top right power; bottom left Apps,
# bottom centre workspaces with their taskbar, bottom right tray and status with the
# Floating / Tiling button. The notification config is valid JSON.
bars_ok() {
  local d bar=$repo/desktops/shared/hypr/demiarch-bar.py layout
  python3 -m json.tool "$repo/desktops/shared/swaync/config.json" >/dev/null || return 1
  for d in floating tiling; do
    [[ " $(desktop_profile_links "$d") " == *" shared/swaync/config.json:swaync/config.json "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " == *" shared/waybar/taskbar.sh:waybar/taskbar.sh "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " == *" shared/waybar/appmenu.py:waybar/appmenu.py "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " == *" shared/waybar/updates.sh:waybar/updates.sh "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/demiarch-bar.py:hypr/demiarch-bar.py "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " != *"waybar/config.jsonc"* ]] || return 1
    [[ " $(desktop_profile_links "$d") " != *"waybar/style.css"* ]] || return 1
  done
  [[ ! -e $repo/desktops/floating/waybar.jsonc && ! -e $repo/desktops/tiling/waybar.jsonc ]] || return 1
  [[ ! -e $repo/desktops/shared/waybar/config.jsonc && ! -e $repo/desktops/shared/waybar/style.css ]] || return 1
  layout=$(PYTHONDONTWRITEBYTECODE=1 python3 - "$bar" <<'PY'
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(json.dumps(mod.DEFAULT_CONFIG["modules"], sort_keys=True, separators=(",", ":")))
PY
) || return 1
  [[ $layout == '{"bottom_center":["workspaces"],"bottom_left":["start"],"bottom_right":["tray","mode","updates","pulseaudio","network","bluetooth","notifications"],"top_center":["date","clock"],"top_left":["settings","window-title","appmenu"],"top_right":["power"]}' ]] || return 1
  grep -q 'settings_btn = Gtk.Button(label="  dA")' "$bar" || return 1
  [[ -x $repo/desktops/shared/waybar/taskbar.sh && -x $repo/desktops/shared/waybar/appmenu.py ]]
}

# native is the old name of tiling and still works.
native_means_tiling() {
  [[ $(desktop_profile_name native) == tiling ]] \
    && [[ $(desktop_profile_get native title) == "Tiling starting mode" ]] \
    && desktop_profile_ready native >/dev/null
}

# A dry run of the hyprland module links every file and writes the hardware layer.
dry_run_links() {
  local out
  out=$(DEMIARCH_DRY_RUN=1 DEMIARCH_USER=$USER HOME=$work/home DEMIARCH_PROFILE=tiling \
    DEMIARCH_SYSROOT=$fixtures/kvm-virtual-machine/root DEMIARCH_VIRT=kvm desktop_apply tiling)
  grep -q 'would link .*/.config/hypr/mode.lua -> .*/desktops/tiling/mode.lua' <<< "$out" \
    && grep -q 'would link .*/.config/hypr/demiarch-bar.py' <<< "$out" \
    && grep -q 'would write the hardware layer to .*/.config/hypr/hardware.lua' <<< "$out"
}

# ly replaced SDDM: the profiles, package module, service and default theme agree.
ly_replaces_sddm() {
  local modules
  modules=$(desktop_profile_modules floating; desktop_profile_modules tiling)
  [[ $modules == *ly* && $modules != *sddm* ]] || return 1
  [[ -f $repo/packages/ly.conf && ! -f $repo/packages/sddm.conf ]] || return 1
  [[ $(module_get ly repo) == "ly python-cairo" ]] || return 1
  [[ $(module_get ly services) == "ly@tty2.service" ]] || return 1
  [[ $(module_get ly setup) == desktop_ly_setup ]] || return 1
  [[ -f $repo/packages/ly/config.ini ]] || return 1
  grep -q '^animation = none$' "$repo/packages/ly/config.ini" || return 1
  grep -q '^bg = 0x002a1d55$' "$repo/packages/ly/config.ini" || return 1
  grep -q '^start_cmd = /etc/ly/demiarch-startup.sh$' "$repo/packages/ly/config.ini" || return 1
  [[ -x $repo/packages/ly/demiarch-startup.sh ]] || return 1
  grep -q '^bigclock = en$' "$repo/packages/ly/config.ini" || return 1
  grep -q '^border_fg = 0x00b9a8f7$' "$repo/packages/ly/config.ini" || return 1
  grep -q '^fg = 0x00e4e1e9$' "$repo/packages/ly/config.ini" || return 1
  grep -q '^colormix_col1 = 0x002a1d55$' "$repo/packages/ly/config.ini" || return 1
  grep -qF 'waylandsessions = /etc/ly/wayland-sessions' "$repo/packages/ly/config.ini" || return 1
  grep -qx 'xinitrc = null' "$repo/packages/ly/config.ini" || return 1
  grep -qx 'xsessions = null' "$repo/packages/ly/config.ini" || return 1
  # shellcheck disable=SC2016  # a literal $, not an expansion
  ! grep -Eq '\$(PREFIX_DIRECTORY|CONFIG_DIRECTORY|PLATFORM_SHUTDOWN_ARG)' "$repo/packages/ly/config.ini" || return 1
  grep -q 'desktop_ly_setup()' "$repo/lib/desktop.sh" || return 1
  grep -q 'getty@tty2.service' "$repo/lib/desktop.sh" || return 1
  ! grep -Rqs 'sddm' "$repo/packages" "$repo/desktops" || return 1
  ! grep -Rqs 'desktop_sddm' "$repo/lib" || return 1
}

# Brave Origin replaced Firefox as the browser both desktops ship, from the vetted AUR package.
brave_is_the_browser() {
  local name modules
  for name in floating tiling; do
    modules=" $(desktop_profile_modules "$name") "
    [[ $modules == *" brave-origin "* && $modules != *" firefox "* ]] || return 1
  done
  [[ $(module_get brave-origin aur) == brave-origin-bin ]] || return 1
  [[ $(aur_vetted_maintainer brave-origin-bin) == brave ]] || return 1
  [[ $(module_get brave-origin setup) == browser_brave_origin_setup ]] || return 1
  grep -qF '"SUPER + W", hl.dsp.exec_cmd(hypr .. "app-open.sh --keybind browser"' "$repo/desktops/shared/hypr/binds.lua" || return 1
  ! grep -q 'firefox' "$repo/desktops/shared/hypr/binds.lua" || return 1
  # Vimium, Enhancer for YouTube and Dark Reader are force-installed by a managed policy.
  jq -e '.ExtensionInstallForcelist | length == 3' "$repo/packages/browser/extensions.json" >/dev/null || return 1
  grep -q 'dbepggeogbaibhgnhhndojpepiihcmeb' "$repo/packages/browser/extensions.json" || return 1
  grep -q 'ponfpcnoihfmfllpaingbgckeeldkhle' "$repo/packages/browser/extensions.json" || return 1
  grep -q 'eimadpbcbfnmbkopoojfekhnkhdbieeh' "$repo/packages/browser/extensions.json" || return 1
  grep -q 'browser/extensions.json' "$repo/lib/desktop.sh" || return 1
  # Nothing in the browser setup leans on sudo rules.
  # Comment lines (such as the sudo timestamp note in lib/common.sh) and the two
  # installer wheel sudoers lines in lib/install-system.sh are not browser sudo rules.
  local sudo_matches
  sudo_matches=$(grep -RnsE 'NOPASSWD|sudoers' "$repo/lib" "$repo/packages" "$repo/desktops" \
    | grep -v '^[^:]*:[0-9]*:[[:space:]]*#' \
    | grep -vE "^.*/lib/install-system\.sh:[0-9]+:echo '%wheel ALL=\(ALL:ALL\) ALL' > /etc/sudoers\.d/10-wheel$" \
    | grep -vE "^.*/lib/install-system\.sh:[0-9]+:chmod 440 /etc/sudoers\.d/10-wheel$" \
    || true)
  [[ -z $sudo_matches ]] || return 1
  ! grep -q '^[^#]*sudo' "$repo/desktops/shared/hypr/wallpaper.sh"
}

# The color helper takes six hex digits from the account's file and writes root's policy.
browser_color_helper() {
  local root=$work/color home=$work/color-home helper=$repo/packages/browser/demiarch-browser-color out
  mkdir -p "$home/.local/state/demiarch" "$root"
  printf '#A1B2C3\n' > "$home/.local/state/demiarch/brave-color"
  DEMIARCH_DESTDIR=$root bash -c "getent() { printf '%s:x:1:1::%s:/bin/bash\n' x '$home'; }; export -f getent; source '$helper'" _ "$USER" || return 1
  out=$(cat "$root/etc/brave/policies/managed/color.json")
  [[ $out == '{"BrowserThemeColor": "#a1b2c3", "BrowserColorScheme": "device"}' ]] || return 1
  [[ $(stat -c %a "$root/etc/brave/policies/managed" "$root/etc/brave/policies/managed/color.json" | tr '\n' ' ') == "755 644 " ]] || return 1
  # Anything else is refused and the policy stays as it was.
  printf '"}, "Evil": "x\n' > "$home/.local/state/demiarch/brave-color"
  ! DEMIARCH_DESTDIR=$root bash -c "getent() { printf '%s:x:1:1::%s:/bin/bash\n' x '$home'; }; export -f getent; source '$helper'" _ "$USER" 2>/dev/null || return 1
  [[ $(cat "$root/etc/brave/policies/managed/color.json") == "$out" ]] || return 1
  # A world-writable policy folder (mode 777) is put back to 0755.
  chmod 777 "$root/etc/brave" "$root/etc/brave/policies/managed"
  printf 'ffffff' > "$home/.local/state/demiarch/brave-color"
  DEMIARCH_DESTDIR=$root bash -c "getent() { printf '%s:x:1:1::%s:/bin/bash\n' x '$home'; }; export -f getent; source '$helper'" _ "$USER" || return 1
  [[ $(stat -c %a "$root/etc/brave" "$root/etc/brave/policies/managed" | tr '\n' ' ') == "755 755 " ]]
}

# matugen colors both desktops: the module links the config and every template, and the
# programs read what it writes.
wallpaper_colors() {
  local name links t
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " == *" matugen "* ]] || return 1
    links=$(desktop_profile_links "$name")
    [[ $links == *"shared/hypr/wallpaper.sh:hypr/wallpaper.sh"* ]] || return 1
    [[ $links == *"shared/wallpapers/demiarch-default.jpg:hypr/wallpapers/demiarch-default.jpg"* ]] || return 1
  done
  [[ $(module_get matugen repo) == *matugen* && $(module_get matugen repo) == *swaybg* ]] || return 1
  links=$(module_get matugen links)
  for t in "$repo"/desktops/shared/matugen/templates/*; do
    [[ $links == *"templates/${t##*/}:~/.config/matugen/templates/${t##*/}"* ]] || return 1
    grep -q "templates/${t##*/}'" "$repo/desktops/shared/matugen/config.toml" || return 1
  done
  grep -q 'pcall(dofile, matugen)' "$repo/desktops/shared/hypr/visuals.lua" || return 1
  grep -q 'm_primary or' "$repo/desktops/shared/hypr/visuals.lua" || return 1
  grep -q '@import "colors.css"' "$repo/desktops/shared/swaync/style.css" || return 1
  [[ -f $repo/desktops/shared/swaync/colors.css ]] || return 1
  # The bar (demiarch-bar) reads the matugen palette from ~/.config/waybar/colors.css.
  [[ -f $repo/desktops/shared/waybar/colors.css ]] || return 1
  grep -q '^@define-color primary ' "$repo/desktops/shared/waybar/colors.css" || return 1
  grep -q '^@define-color primary ' "$repo/desktops/shared/matugen/templates/waybar.css" || return 1
  grep -q '"waybar", "colors.css"' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  grep -q "output_path = '~/.config/waybar/colors.css'" "$repo/desktops/shared/matugen/config.toml" || return 1
  # Rofi is gone: no rofi module, package or theme.
  [[ ! -e $repo/packages/rofi.conf && ! -e $repo/desktops/shared/rofi ]] || return 1
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " != *" rofi "* ]] || return 1
  done
  grep -q 'wallpaper.sh start' "$repo/desktops/shared/hypr/autostart.lua" \
    && grep -q '"SUPER + ALT + B".*wallpaper.sh next' "$repo/desktops/shared/hypr/binds.lua" \
    && grep -q 'source-color-index 0' "$repo/desktops/shared/hypr/wallpaper.sh" \
    && grep -q '"SUPER + ALT + C".*wallpaper.sh screen' "$repo/desktops/shared/hypr/binds.lua" \
    && grep -q 'hypr/wallpapers/demiarch-default.jpg' "$repo/desktops/shared/hypr/wallpaper.sh" \
    && head -c 3 "$repo/desktops/shared/wallpapers/demiarch-default.jpg" | od -An -tx1 | grep -q 'ff d8 ff' \
    && (( $(stat -c %s "$repo/desktops/shared/wallpapers/demiarch-default.jpg") < 5000000 )) \
    && grep -q 'brave-color' "$repo/desktops/shared/matugen/config.toml" \
    && [[ -x $repo/desktops/shared/hypr/wallpaper.sh ]]
}

# Plugins on both desktops, hyprbars too (off in Tiling mode), and every plugin setting is
# guarded so a machine without them still loads its config.
plugins_ok() {
  local name script=$repo/desktops/shared/hypr/plugins.sh lua=$repo/desktops/shared/hypr/plugins.lua
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " == *" hyprland-plugins "* ]] || return 1
  done
  # demiArch builds them itself: build tools, no hyprpm; what is built is pinned in the manifest.
  [[ $(module_get hyprland-plugins repo) == *base-devel* && $(module_get hyprland-plugins repo) != *hyprpm* ]] || return 1
  local manifest=$repo/desktops/shared/hypr/plugins.manifest
  grep -Eq '^borders-plus-plus +https://github.com/hyprwm/hyprland-plugins [0-9a-f]{40} .* both ' "$manifest" || return 1
  grep -Eq '^hyprfocus +https://github.com/hyprwm/hyprland-plugins [0-9a-f]{40} .* both ' "$manifest" || return 1
  grep -Eq '^dynamic-cursors +https://github.com/VirtCode/hypr-dynamic-cursors [0-9a-f]{40} .* both ' "$manifest" || return 1
  grep -Eq '^hyprbars +https://github.com/hyprwm/hyprland-plugins [0-9a-f]{40} .* both ' "$manifest" || return 1
  grep -q 'loaded("plugin.dynamic_cursors.enabled")' "$lua" && grep -q 'loaded("plugin.hyprfocus.enable")' "$lua" || return 1
  local common=$repo/desktops/shared/hypr/mode-common.lua
  grep -q 'hl.get_config("plugin.hyprbars.bar_height") ~= nil' "$common" || return 1
  # Title bars are controlled by saved_hyprbars() (default floating), turning hyprbars on or off.
  grep -q 'local hyprbars_enabled = (hyprbars_setting == "both") or (hyprbars_setting == mode)' "$common" || return 1
  grep -q 'enabled = true' "$common" && grep -q 'enabled = false' "$common" || return 1
  ! grep -q 'plugin.hyprbars' "$lua" || return 1
  grep -q 'first-login.sh start' "$repo/desktops/shared/hypr/autostart.lua" || return 1
  # The title bar is black with primary (matugen) title text.
  grep -q 'bar_color = "rgba(000000ff)"' "$repo/desktops/shared/hypr/mode-common.lua" || return 1
  grep -q 'col = { text = m_primary or' "$repo/desktops/shared/hypr/mode-common.lua" || return 1
  grep -q 'm_{{name}} = "rgba({{value.default.hex_stripped}}ff)"' "$repo/desktops/shared/matugen/templates/hyprland.lua" || return 1
  # No passwordless sudo, ever (and the plugins need no sudo at all).
  ! grep -q 'NOPASSWD\|sudoers' "$script" "$repo/lib/desktop.sh" || return 1
  [[ -x $script ]]
}


# Idle only starts the screensaver: no auto-lock, screen off or suspend; one lock path only.
idle_order() {
  local name idle=$repo/desktops/shared/hypr/hypridle.conf
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " == *" screensaver "* ]] || return 1
  done
  [[ $(module_get screensaver aur) == python-terminaltexteffects ]] || return 1
  grep -q '^python-terminaltexteffects ' "$repo/packages/aur-vetted.list" || return 1
  [[ -x $repo/desktops/shared/hypr/screensaver.sh && -s $repo/desktops/shared/hypr/screensaver.txt ]] || return 1
  [[ $(module_get screensaver links) == *screensaver-small.txt* ]] || return 1
  (( $(LC_ALL=C.UTF-8 wc -L < "$repo/desktops/shared/hypr/screensaver.txt") <= 90 )) && (( $(grep -c . "$repo/desktops/shared/hypr/screensaver.txt") >= 20 )) || return 1
  [[ $(grep -oE '^ *timeout = [0-9]+' "$idle" | awk '{printf "%s ", $3}') == "300 " ]] || return 1
  grep -q 'screensaver.sh start' "$idle" && grep -q 'inhibit_sleep = 3' "$idle" \
    && grep -q 'after_sleep_cmd = .*hl.dsp.dpms' "$idle" || return 1
  ! grep -q 'exec_cmd("hyprlock")' "$repo"/desktops/*/mode.lua || return 1
  grep -q 'allow_session_lock_restore = true' "$repo/desktops/shared/hypr/visuals.lua" \
    && grep -q 'demiarch-screensaver' "$repo/desktops/shared/hypr/rules.lua"
}

# Kernel messages stay off the console (they printed over the ly login).
quiet_console() {
  local dest
  dest=$(mktemp -d)
  (as_root() { "$@"; }; DEMIARCH_DESTDIR=$dest desktop_quiet_console >/dev/null 2>&1) || true
  grep -qx 'kernel.printk = 3 3 3 3' "$dest/etc/sysctl.d/20-demiarch-quiet-printk.conf"
  local rc=$?
  chmod -R u+w "$dest" 2>/dev/null; rm -rf "$dest" 2>/dev/null

  return "$rc"
}


# ─────────────────────────────────────────────────────────────────────────────────── Grok Bot ──
# Grok Bot is a default app on both desktops: a vendored PKGBUILD (no AUR), an updater that runs
# from converge, an autostart, a workspace 3 rule and Super+G.
grok_bot_wired() {
  local name dir=$repo/packages/grok-bot dep file binds
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " == *" grok-bot "* ]] || return 1
  done
  [[ $(module_get grok-bot setup) == desktop_grok_bot_setup && -z $(module_get grok-bot aur) ]] || return 1
  [[ -x $dir/demiarch-grok-bot-update && -x $repo/tools/grok-bot ]] || return 1
  # The module installs everything the PKGBUILD needs to build and to run.
  while IFS= read -r dep; do
    [[ " $(module_get grok-bot repo) " == *" $dep "* ]] || { echo "module lacks $dep" >&2; return 1; }
  done < <(sed -n '/^depends=(/,/^)/p;/^makedepends=/p' "$dir/PKGBUILD" | grep -oE "[a-z][a-z0-9-]+" | grep -vE '^(depends|makedepends)$')
  # The files the PKGBUILD pins are the files in the repo.
  for file in grok-bot.sh linux-tray.cjs extract-asar.py; do
    grep -q "$(sha256sum "$dir/$file" | cut -d' ' -f1)" "$dir/PKGBUILD" || return 1
  done
  grep -q '^pkgname=grok-bot-bin$' "$dir/PKGBUILD" && [[ -s $dir/LICENSE ]] || return 1
  binds=$repo/desktops/shared/hypr/binds.lua
  [[ $(grep -c 'SUPER + G"' "$binds") == 1 ]] || return 1
  ! grep -rn 'SUPER + G"' "$repo"/desktops/floating "$repo"/desktops/tiling "$repo"/desktops/shared/hypr/plugins.lua || return 1
  ! grep -q "command -v grok-bot" "$repo/desktops/shared/hypr/autostart.lua" \
    && grep -q 'class = "^(grok-bot)$"' "$repo/desktops/shared/hypr/rules.lua" \
    && grep -q 'workspace = "3 silent"' "$repo/desktops/shared/hypr/rules.lua" \
    && grep -q 'Super + G' "$repo/desktops/floating/cheatsheet.txt" \
    && grep -q 'Super + G' "$repo/desktops/tiling/cheatsheet.txt"
}

# The app itself is never in the repo: no .deb, no asar, no package, no compiled program.
# A session starts on workspace 3 (#141). Each desktop's mode file is loaded with a stub hl
# that records event handlers and dispatches. The hyprland.start handlers must switch to
# workspace 3, and a config reload must not switch, so the workspace in view stays.
starts_on_workspace_3() {
  local d home ok=0
  command -v lua >/dev/null || return 1
  home=$work/ws3
  mkdir -p "$home/.config/hypr"
  cp "$repo"/desktops/shared/hypr/*.lua "$home/.config/hypr/"
  cat > "$home/probe.lua" <<'LUA'
local handlers, dispatched = {}, {}
local function stub(name)
  return setmetatable({}, {
    __index = function(_, k) return stub(name .. "." .. k) end,
    __call = function(_, ...) return { call = name, args = { ... } } end,
  })
end
hl = setmetatable({}, {
  __index = function(_, k)
    if k == "on" then
      return function(event, fn) handlers[event] = handlers[event] or {}; table.insert(handlers[event], fn) end
    elseif k == "dispatch" then
      return function(d) table.insert(dispatched, d) end
    elseif k == "get_config" then
      return function() return nil end
    end
    return stub("hl." .. k)
  end,
})
local home = ...
package.path = home .. "/.config/hypr/?.lua;" .. package.path; require("mode")
local function fire(ev)
  dispatched = {}
  for _, fn in ipairs(handlers[ev] or {}) do fn() end
  local out = {}
  for _, d in ipairs(dispatched) do
    local a = d.args and d.args[1]
    out[#out+1] = tostring(d.call) .. (type(a) == "table" and a.workspace and ("=" .. tostring(a.workspace)) or "")
  end
  return table.concat(out, ",")
end
print("start: " .. fire("hyprland.start"))
print("reload: " .. fire("config.reloaded"))
LUA
  for d in floating tiling; do
    cp "$repo/desktops/$d/mode.lua" "$home/.config/hypr/mode.lua"
    HOME=$home lua "$home/probe.lua" "$home" > "$home/$d.out" 2>&1 || { ok=1; continue; }
    grep -qx 'start: hl.dsp.focus=3' "$home/$d.out" || ok=1
    grep -qx 'reload: ' "$home/$d.out" || ok=1
  done
  return $ok
}

grok_bot_not_shipped() {
  local file
  [[ -z $(find "$repo/.." -path '*/.git' -prune -o \( -name '*.deb' -o -name '*.asar' -o -name '*.pkg.tar.*' -o -name 'chrome-sandbox' \) -print | head -n1) ]] || return 1
  while IFS= read -r file; do
    [[ $(head -c 4 "$file") == $'\x7fELF' ]] && return 1
  done < <(find "$repo/packages/grok-bot" -type f)
  grep -q 'downloads.cursor.com' "$repo/packages/grok-bot/demiarch-grok-bot-update"
}

# gb_stubs DIR: fake curl, pacman, makepkg and friends, so the updater runs with no network.
gb_stubs() {
  local d=$1
  mkdir -p "$d"
  cat > "$d/curl" <<'STUB'
#!/usr/bin/env bash
echo "curl $*" >> "$GB_LOG"
for a in "$@"; do [[ $a == *api2.cursor.sh* ]] && { cat "$GB_FEED"; exit 0; }; done
while (( $# )); do [[ $1 == --output ]] && { printf debdata > "$2"; exit 0; }; shift; done
exit 1
STUB
  printf '#!/usr/bin/env bash\nexit 0\n' > "$d/bsdtar"
  cat > "$d/makepkg" <<'STUB'
#!/usr/bin/env bash
echo "makepkg $* (as $(id -un))" >> "$GB_LOG"
v=$(sed -n 's/^pkgver=//p' PKGBUILD); r=$(sed -n 's/^pkgrel=//p' PKGBUILD)
pkg=$PWD/grok-bot-bin-$v-$r-x86_64.pkg.tar.zst
case $1 in --packagelist) echo "$pkg" ;; *) : > "$pkg" ;; esac
STUB
  cat > "$d/pacman" <<'STUB'
#!/usr/bin/env bash
case $1 in
  -Q) [[ -n ${GB_INSTALLED:-} ]] && echo "grok-bot-bin $GB_INSTALLED" || exit 1 ;;
  -U) echo "pacman $*" >> "$GB_LOG" ;;
esac
STUB
  # shellcheck disable=SC2016  # these are the stubs' own lines, written out as they are
  printf '#!/usr/bin/env bash\necho "sudo $*" >> "$GB_LOG"\nexec "$@"\n' > "$d/sudo"
  # shellcheck disable=SC2016
  printf '#!/usr/bin/env bash\n[[ $1 == "$2" ]] && echo 0 || { [[ $(printf "%%s\\n%%s\\n" "$1" "$2" | sort -V | head -n1) == "$1" ]] && echo -1 || echo 1; }\n' > "$d/vercmp"
  chmod +x "$d"/*
}

# gb_run INSTALLED FEEDFILE [ARGS]: run the updater with the stubs; output goes to $work/gb.out.
gb_run() {
  local installed=$1 feed=$2; shift 2
  : > "$work/gb.log"
  GB_LOG=$work/gb.log GB_FEED=$feed GB_INSTALLED=$installed HOME=$work/gbhome USER=$(id -un) \
    PATH=$work/gbstub:$PATH DEMIARCH_ROOT=$repo \
    bash "$repo/packages/grok-bot/demiarch-grok-bot-update" "$@" > "$work/gb.out" 2>&1
}

grok_bot_updater() {
  local commit=0123456789abcdef0123456789abcdef01234567 good bad build
  gb_stubs "$work/gbstub"
  mkdir -p "$work/gbhome/.local/bin"
  good=$work/feed-good.json bad=$work/feed-bad.json
  printf '{"debUrl":"https://downloads.cursor.com/grokbot/stable/%s/linux/x64/grok-bot_9.8.7_amd64.deb","version":"9.8.7","commitSha":"%s"}' "$commit" "$commit" > "$good"

  # Not installed yet: builds as the account, then installs with sudo pacman -U.
  gb_run '' "$good" || return 1
  build=$work/gbhome/.cache/demiarch/grok-bot-bin
  grep -q '^pkgver=9.8.7$' "$build/PKGBUILD" && grep -q "^_commit=$commit$" "$build/PKGBUILD" \
    && grep -q "$(printf debdata | sha256sum | cut -d' ' -f1)" "$build/PKGBUILD" || return 1
  grep -q '^pkgver=1\.' "$repo/packages/grok-bot/PKGBUILD" || return 1   # the repo copy is untouched
  grep -q 'makepkg -f' "$work/gb.log" && grep -q "^sudo pacman -U" "$work/gb.log" || return 1
  ! grep -qE 'git|aur\.archlinux' "$work/gb.log" || return 1
  # Already at that version, or newer: nothing is built or installed.
  gb_run 9.8.7-1 "$good" || return 1
  ! grep -qE 'makepkg|pacman -U' "$work/gb.log" || return 1
  gb_run 10.0.0-2 "$good" || return 1
  ! grep -qE 'makepkg|pacman -U' "$work/gb.log" || return 1
  # An older one is replaced; --build-only builds but never installs.
  gb_run 9.0.0-1 "$good" --build-only || return 1
  grep -q makepkg "$work/gb.log" && ! grep -q 'pacman -U' "$work/gb.log" || return 1
  # A dry run does not touch the network.
  DEMIARCH_DRY_RUN=1 gb_run '' "$good" || return 1
  ! grep -qE 'curl|makepkg' "$work/gb.log" || return 1
  # Strict feed: a wrong host, a short commit or a missing field stops it before any download.
  printf '{"debUrl":"https://evil.example/grok-bot_9.8.7_amd64.deb","version":"9.8.7","commitSha":"%s"}' "$commit" > "$bad"
  ! gb_run '' "$bad" && ! grep -qE 'output|makepkg' "$work/gb.log" || return 1
  printf '{"debUrl":"https://downloads.cursor.com/x","version":"9.8.7","commitSha":"abc"}' > "$bad"
  ! gb_run '' "$bad" && ! grep -qE 'output|makepkg' "$work/gb.log" || return 1
  printf '{"version":"9.8.7"}' > "$bad"
  ! gb_run '' "$bad" && ! grep -qE 'output|makepkg' "$work/gb.log" || return 1
  printf '{"debUrl":"https://downloads.cursor.com/grokbot/stable/%s/linux/x64/grok-bot_9.8.7_amd64.deb","version":"9.8.7; rm -rf ~","commitSha":"%s"}' "$commit" "$commit" > "$bad"
  ! gb_run '' "$bad" && ! grep -qE 'output|makepkg' "$work/gb.log" || return 1
}

# A feed problem warns and the module step still succeeds, so install and update carry on.
grok_bot_failure_is_soft() {
  printf '{"version":"1"}' > "$work/feed-bad.json"
  (
    export GB_LOG=$work/gb.log GB_FEED=$work/feed-bad.json GB_INSTALLED='' HOME=$work/gbhome USER
    USER=$(id -un) PATH=$work/gbstub:$PATH DEMIARCH_ROOT=$repo
    desktop_grok_bot_setup
  ) >/dev/null 2>&1
}

# A hand-copied update-grok-bot becomes a link to ours; the old file is kept in the backups.
grok_bot_adopts_old_updater() {
  local old=$work/gbhome/.local/bin/update-grok-bot
  printf '#!/usr/bin/env bash\n# builds grok-bot-bin from the AUR clone\nsudo pacman -U x\n' > "$old"
  gb_run 99.0.0-1 "$work/feed-good.json" || return 1
  [[ -L $old && $(readlink "$old") == */packages/grok-bot/demiarch-grok-bot-update ]] || return 1
  grep -rq 'AUR clone' "$work/gbhome/.local/state/demiarch/backups"
}

# The update counter: both bars have it, it is always visible, it reads only a cache in the bar
# and counts only the demiArch releases behind (demiArch #35); pacman, vetted AUR and the
# releases list are all mocked here, no network, no pacman.
update_counter_ok() {
  local script=$repo/desktops/shared/waybar/updates.sh bin=$work/upd/bin out
  local d
  for d in floating tiling; do
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/demiarch-bar.py:hypr/demiarch-bar.py "* ]] || return 1
    grep -q 'waybar/updates.sh:waybar/updates.sh' "$repo/desktops/$d/profile.conf" || return 1
  done
  # Right click opens a menu with the releases page and the update channel (demiArch #182).
  grep -q 'releases_page=https://github.com/berition/demiArch/releases$' "$script" || return 1
  grep -q '"Right click: Releases, update channel"' "$script" || return 1
  ! grep -q 'issues/1\|Roadmap' "$script" || return 1
  # demiarch-bar puts the counter in the bottom right pill, always, and right click opens the menu.
  PYTHONDONTWRITEBYTECODE=1 python3 - "$repo/desktops/shared/hypr/demiarch-bar.py" <<'PY' || return 1
import importlib.util, sys
spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
assert "updates" in mod.DEFAULT_CONFIG["modules"]["bottom_right"]
PY
  grep -q '"menu",' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  grep -q '"--anchor",' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  grep -q '"southeast",' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  grep -q '"id": "releases", "label": "Releases"' "$script" || return 1
  grep -q '"id": "channel",  "label": "Update channel"' "$script" || return 1
  grep -q 'pacman-contrib' "$repo/packages/utilities.conf" || return 1
  mkdir -p "$bin" "$work/upd/tb/packages" "$work/upd/cache"
  printf 'foo  someone  vetted\n' > "$work/upd/tb/packages/aur-vetted.list"
  printf '#!/bin/sh\nprintf "linux 1 -> 2\\nbar 1 -> 2\\n"\n' > "$bin/checkupdates"
  printf '#!/bin/sh\ncase "$1" in -Qq) exit 0;; -Q) echo "$3 1.0-1";; esac\n' > "$bin/pacman"
  printf '#!/bin/sh\n[ "$1" = "$2" ] && echo 0 || echo 1\n' > "$bin/vercmp"
  printf '#!/bin/sh\ncase "$*" in\n *aur.archlinux*) echo %s;;\n *api.github*) echo %s;;\nesac\n' \
    "'{\"results\":[{\"Name\":\"foo\",\"Version\":\"2-1\",\"Maintainer\":\"someone\"}]}'" "'[{\"tag_name\":\"v9.9.9\",\"draft\":false,\"prerelease\":false}]'" > "$bin/curl"
  chmod +x "$bin"/*
  echo 0.1.0 > "$work/upd/tb/VERSION"
  local env=(env "PATH=$bin:$PATH" "XDG_CACHE_HOME=$work/upd/cache" "DEMIARCH_TOOLBOX_DIR=$work/upd/tb" "DEMIARCH_STATE_FILE=$work/upd/none")
  # With no cache it answers at once (icon only), and always gives valid JSON.
  out=$("${env[@]}" bash "$script" show) || return 1
  jq -e '.text | length > 0' <<<"$out" >/dev/null || return 1
  # That first look started a refresh in the background; let it finish.
  for _ in 1 2 3 4 5 6 7 8 9 10; do [[ -s $work/upd/cache/demiarch/updates.cache ]] && break; sleep 0.3; done
  sleep 0.3
  out=$("${env[@]}" bash "$script" show)
  # 2 pacman + 1 AUR + 1 release behind: only the release counts on the badge.
  jq -e '.class == "pending" and (.text | endswith(" 1"))' <<<"$out" >/dev/null || return 1
  jq -e '.tooltip | contains("System packages: 2") and contains("Vetted AUR packages: 1")' <<<"$out" >/dev/null || return 1
  # Offline: the lookups fail, the last answers stay, and nothing hangs.
  printf '#!/bin/sh\nexit 6\n' > "$bin/curl"
  rm -f "$work/upd/cache/demiarch/updates.lock"
  "${env[@]}" bash "$script" refresh || return 1
  jq -e '.text | endswith(" 1")' <<<"$("${env[@]}" bash "$script" show)" >/dev/null || return 1
}

# The dA mark on the Apps button: a matugen template (follows the theme), a first copy, and
# demiarch-bar draws it on the Apps button.
start_button_mark() {
  local bar=$repo/desktops/shared/hypr/demiarch-bar.py
  grep -q 'colors.surface' "$repo/desktops/shared/matugen/templates/mark.svg" || return 1
  grep -q 'templates.mark' "$repo/desktops/shared/matugen/config.toml" || return 1
  grep -q 'templates/mark.svg' "$repo/packages/matugen.conf" || return 1
  grep -q 'waybar/mark.svg' "$repo/lib/desktop.sh" || return 1
  grep -q '"waybar", "mark.svg"' "$bar" || return 1
  grep -q 'resolve_mark_svg_path()' "$bar" || return 1
  grep -q 'apps_btn.set_image(img)' "$bar" || return 1
  [[ -s $repo/desktops/shared/waybar/mark.svg ]]
}

# The Apps button shows only the dA mark: no "Apps" text, the tooltip stays, and the button is
# 51px wide (23px mark + 2 x 14px).
start_button_only_mark() {
  local bar=$repo/desktops/shared/hypr/demiarch-bar.py apps
  apps=$(sed -n '/^        def _make_apps_button(self):/,/^        def /p' "$bar")
  ! grep -q 'set_label("Apps")' <<< "$apps" || return 1
  grep -q 'apps_btn.set_tooltip_text("All your programs (Super+Space)")' <<< "$apps" || return 1
  grep -q 'apps_btn.set_size_request(51, -1)' <<< "$apps" || return 1
  sed -n '/^\.demiarch-apps-btn {{/,/^}}/p' "$bar" | grep -q 'min-width: 51px;'
}

# The Apps button in the bottom left pill (#48): no padding of its own, the mark centered, and
# inner corners that follow the pill's edge-anchored corners.
start_button_spacing_ok() {
  local bar=$repo/desktops/shared/hypr/demiarch-bar.py apps
  apps=$(sed -n '/^\.demiarch-apps-btn {{/,/^}}/p' "$bar")
  grep -qx '  padding: 0;' <<< "$apps" || return 1
  grep -qx '  margin: 0;' <<< "$apps" || return 1
  grep -qx '  border-radius: 0 {r_big}px 0 0;' <<< "$apps" || return 1
  grep -q 'Pixbuf.new_from_file_at_scale(svg, 23, 26, True)' "$bar"
}

check "module files have a title and a description" module_files_ok
check "steam.conf asks for multilib and detected 32-bit graphics" steam_file_ok
check "steam on the nvidia desktop gets lib32-nvidia-utils" steam_nvidia
check "steam on the amd laptop gets lib32-vulkan-radeon even with LIB32_DRIVERS=no" steam_amd_even_when_lib32_off
check "floating and tiling list real modules and real files" profiles_ok
check "the entry file pulls in every small layer, and each is linked" layers_ok
check "floating floats with Alt+Tab; tiling uses the keyboard-driven layout and keys" modes_differ
check "rules cover games, Steam, dialogs, Picture-in-Picture and Xwayland" rules_cover_everyday_apps
check "the terminal does not remember a huge size on the floating desktop" terminal_does_not_remember_size
check "Ghostty is the terminal everywhere (binds, bar, screensaver, update button)" ghostty_is_the_terminal
check "the Ghostty config is written once and then left alone" ghostty_config_written_once
check "the default apps page and DEMIARCH_OPTIONAL_APPS agree, and both desktops install them" optional_apps_agree
check "every matugen template is linked" matugen_templates_linked
check "the bundled Neovim config is copied once, never over your own" nvim_config_copied_once

# vi -> nvim (#571): desktop_nvim_setup links /usr/local/bin/vi to Neovim, idempotently, and
# never over a real file there.
check "nvim: vi is linked to Neovim, idempotently, never over a real file (#571)" \
  bash "$repo/tests/test-nvim-vi-symlink-571.sh"

# Neovim Standard / Vim modes (#573). Static checks always run; the headless Neovim
# checks are skipped when nvim is not installed.
check "nvim: Standard mode by default, Vim mode toggle, shared shortcuts and chrome (#573)" \
  python3 "$repo/tests/test-nvim-mode-573.py"
check "Vesktop's midnight theme is turned on once" vesktop_theme_on_once
check "Vesktop's theme file is refreshed once per release, old one kept as .bak" vesktop_theme_refreshed
check "demiArch never sets GTK_THEME" no_gtk_theme_env
check "the GTK folders exist for matugen's gtk.css, with named colors and variables" gtk_folders_made
check "the power menu is a rofi dmenu and runs the chosen action" power_menu_is_rofi
check "native GTK menus close on a click outside, through their own backdrop" \
  menu_closes_on_outside_click

check "Maple Mono NF is the monospace font, with each script's standard font in fontconfig" fonts_are_maple_with_standards

# Cursive UI (#74): the demiArch UI surfaces use the italic (cursive) face of Maple Mono NF,
# while terminals (Ghostty, kitty) keep the upright face.
ui_uses_maple_cursive() {
  local d=$repo/desktops/shared block
  # The bar (demiarch-bar) and the GTK app menu popup.
  block=$(awk '/^\* \{\{/ { f = 1 } f { print } f && /^\}\}/ { exit }' "$d/hypr/demiarch-bar.py")
  grep -q 'font-family: "Maple Mono NF"' <<< "$block" && grep -q 'font-style: italic;' <<< "$block" || return 1
  block=$(awk '/^    menu \{/ { f = 1 } f { print } f && /^    \}/ { exit }' "$d/waybar/appmenu.py")
  grep -q 'font-family: "Maple Mono NF"' <<< "$block" && grep -q 'font-style: italic;' <<< "$block" || return 1
  # SwayNC.
  block=$(awk '/^\* \{/ { f = 1 } f { print } f && /^\}/ { exit }' "$d/swaync/style.css")
  grep -q 'font-family: "Maple Mono NF"' <<< "$block" && grep -q 'font-style: italic;' <<< "$block" || return 1
  # Native GTK3 settings apps (shared demiarch_gtk.py stylesheet).
  block=$(awk '/^window\.demiarch-settings \{/ { f = 1 } f { print } f && /^\}/ { exit }' "$d/hypr/demiarch_gtk.py")
  grep -q 'font-family: "Maple Mono NF"' <<< "$block" && grep -q 'font-style: italic;' <<< "$block" || return 1
  # Hyprlock: every label and the password field name the italic face (Pango font description).
  [[ $(grep -c '^label {' "$d/hypr/hyprlock.conf") -ge 2 ]] || return 1
  [[ $(grep -c 'font_family = Maple Mono NF Italic$' "$d/hypr/hyprlock.conf") -eq      $(( $(grep -c '^label {' "$d/hypr/hyprlock.conf") + $(grep -c '^input-field {' "$d/hypr/hyprlock.conf") )) ]] || return 1
  ! grep -Eq 'font_family = Maple Mono NF$' "$d/hypr/hyprlock.conf" || return 1
  # Hyprtoolkit dialogs (matugen template written to ~/.config/hypr/hyprtoolkit.conf).
  grep -q '^font_family = Maple Mono NF Italic$' "$d/matugen/templates/hyprtoolkit.conf" || return 1
  # Terminals stay upright.
  grep -q '^font-family = Maple Mono NF$' "$d/ghostty/demiarch.conf" || return 1
  ! grep -rIqi 'italic' "$d/ghostty" || return 1
  grep -q 'font_family Maple Mono NF\\n' "$repo/lib/desktop.sh" || return 1
  ! grep -qi 'italic' <(grep 'font_family Maple Mono NF' "$repo/lib/desktop.sh") || return 1
  # The pinned Maple Mono NF zip ships the italic faces (checked above by version + checksum).
  grep -q 'MapleMono-NF.zip' "$repo/lib/apps.sh" || return 1
}
check "cursive Maple Mono NF across the UI (the bar, SwayNC, GTK3 apps, Hyprlock, Hyprtoolkit), terminals upright (#74)" \
  ui_uses_maple_cursive
check "windows are placed (remembered, cascaded) on both installs" window_placement_both
check "btop reloads its theme on SIGUSR2 from matugen, and the launcher starts btop itself (#100)" btop_reloads_on_usr2
check "Spicetify is pinned with its update check off" spicetify_pinned
check "Millennium and Material-Theme are pinned, with Millennium's updaters off" steam_millennium_pinned
check "demiarch-steam hooks Millennium in and installs the skin in millennium/themes" steam_hooked_from_second_start

# GE-Proton (demiArch #111): pinned with a SHA-256 and installed by desktop_steam_setup into
# Steam's system-wide compatibilitytools.d; demiarch-steam sets it as Steam's default tool
# (CompatToolMapping "0") by the internal name in its compatibilitytool.vdf. More cases are in
# test-steam.sh and run-update-tests.sh.
ge_proton_pinned() {
  grep -Eq '^DEMIARCH_PROTON_GE_VERSION=GE-Proton[A-Za-z0-9._-]+$' "$repo/lib/apps.sh"     && grep -Eq '^DEMIARCH_PROTON_GE_SHA256=[0-9a-f]{64}$' "$repo/lib/apps.sh" || return 1
  grep -q 'steam_proton_ge_setup' "$repo/lib/apps.sh" || return 1
  grep -q 'compatibilitytools.d' "$repo/lib/apps.sh" || return 1
  grep -q 'proton-ge-version' "$repo/lib/apps.sh" && grep -q 'proton-ge-version' "$repo/packages/steam/demiarch-steam" || return 1
  grep -q 'compatibilitytool.vdf' "$repo/packages/steam/demiarch-steam" || return 1
  grep -q 'proton_default' "$repo/packages/steam/demiarch-steam"
}
check "GE-Proton is pinned with a SHA-256 and demiarch-steam makes it Steam's default (#111)" ge_proton_pinned
check "real graphics never get the virtual machine's software renderer" no_software_render_next_to_real_gpu
check "an old hardware layer loses the VM lines on a real NVIDIA desktop" old_vm_block_dropped
check "NVIDIA keeps video memory over suspend, with the sleep services on" nvidia_sleep_set_up
check "AMD processors get iommu=pt at install and through converge, once" amd_iommu_pt
check "the default keys that fit demiArch are on both desktops" keys_shared
check "Floating Super+H/J/K/L focuses and warps; lock needs a second modifier (#170)" standard_focus_and_lock_keys

# Floating Super+H/J/K/L also raises the newly focused window (#197).
check "Super+H/J/K/L focuses, raises the newly focused window, and warps in both modes (#197, #172)" \
  bash "$repo/tests/test-floating-raise-197.sh"
check "Floating and Tiling unified behavior, Title bars setting, and Floating install default (#172)" \
  bash "$repo/tests/test-modes-titlebars-172.sh"
check "Title bars off for the active mode hides hyprbars with a catch-all no_bar rule (#411)" \
  bash "$repo/tests/test-hyprbars-disabled-411.sh"
check "Windows settings page with Title bars and Focus on hover (#274)" \
  bash "$repo/tests/test-windows-settings-274.sh"
check "Tiling defaults to dwindle, with layout and layout options in Windows settings (#386)" \
  bash "$repo/tests/test-tiling-layout-386.sh"
check "Keyboard settings: swap Caps Lock and Super, off by default (#388)" \
  bash "$repo/tests/test-caps-super-swap-388.sh"
check "Automatic updates toggle, off by default (#390)" \
  bash "$repo/tests/test-auto-update-390.sh"
check "Notifications: swaync popup position setting, bottom right by default (#287)" \
  bash "$repo/tests/test-swaync-position-287.sh"
check "Notifications: shift clear of a panel open in the same corner (#384, mocked)" \
  bash "$repo/tests/test-notification-clearance-384.sh"
check "Floating windows remember their position and size when switching to Tiling and back (#179, mock hyprctl)" \
  bash "$repo/tests/test-floating-geometry-179.sh"
check "Tiled windows keep their order when switching to Floating and back to Tiling (#448, mock hyprctl)" \
  bash "$repo/tests/test-tiling-order-448.sh"
check "wobbly windows on with the chosen settings, tiled windows excluded" wobbly_windows_enabled
check "/etc/os-release says demiArch and keeps ID=arch" os_release_is_demiarch
check "demiarch_codename reads core/CODENAME (Munitus), trimmed or empty" codename_is_read
check "/etc/os-release codename fallbacks, replaced VERSION_ID/VERSION_CODENAME" os_release_codename_fallbacks
check "no user-facing text still says Demiarch" brand_is_demiarch

# The brand check must still fail on a user-facing Demiarch, and must not depend on
# grep -q closing the pipe early under pipefail (#696).
brand_check_catches_user_facing_text() {
  local plant=$repo/tests/.brand-plant-696.txt status=0
  printf 'Welcome to Demiarch\n' > "$plant"
  brand_is_demiarch && status=1
  rm -f "$plant"
  (( status == 0 )) || return 1
  brand_is_demiarch
}
check "brand check fails on user-facing Demiarch and ignores the pipe race (#696)" \
  brand_check_catches_user_facing_text
check "every repo URL points at berition/demiArch" repo_urls_are_demiarch
check "the loading screen is installed, first in autostart, with ways out" loading_screen_wired
check "the loading screen fades when ready or at the timeout, and can be turned off" loading_screen_works
check "nvidia hardware layer has the graphics environment and both monitors" machine_nvidia
check "a virtual machine gets software rendering and no nvidia environment" machine_virtual
check "a laptop hardware layer uses the keymap and reverses touchpad scrolling" machine_laptop_touchpad
check "vim is not a module, so install would fall back to pacman" names_dispatch
check "waybar and swaync replace HyprPanel, and desktop modules use only vetted AUR packages" waybar_replaces_hyprpanel

# Global app menu (#16): D-Bus AppMenu registrar + Hyprland watcher, GTK menu export env,
# Waybar menu slots after the always-shown active window title, and unit tests.
global_app_menu_ok() {
  [[ $(module_get waybar repo) == *appmenu-gtk-module* ]] || return 1
  grep -q 'hl.env("GTK_MODULES", "appmenu-gtk-module")' "$repo/desktops/shared/hypr/autostart.lua" || return 1
  grep -q 'appmenu.py daemon' "$repo/desktops/shared/hypr/autostart.lua" || return 1
  grep -q 'read_appmenu_slot("title")' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  grep -q 'add_class("demiarch-appmenu-btn")' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  grep -q 'add_class("demiarch-title-card")' "$repo/desktops/shared/hypr/demiarch-bar.py" || return 1
  python3 "$tests_directory/test-appmenu.py" >/dev/null
}

check "the bar is demiarch-bar: six panels, date and time cards, workspaces with their taskbar" bars_ok
check "global app menu registrar, slots, title fallback and unit tests" global_app_menu_ok
check "native still works and means tiling" native_means_tiling

check "a dry run links every file and writes the hardware layer" dry_run_links
check "the desktops use ly instead of SDDM" ly_replaces_sddm
check "Brave Origin is the browser, from the vetted AUR package, with no sudo rules" brave_is_the_browser
check "the update counter is on both bars, always visible, offline-safe" update_counter_ok
check "the dA mark is on the Apps button and follows the theme" start_button_mark
check "the Apps button shows only the dA mark, tooltip kept" start_button_only_mark
check "the Apps button has even gaps, matching inner corners and no space label (#48)" \
  start_button_spacing_ok

check "the browser color helper accepts only a color and fixes loose policy folders" browser_color_helper
check "screensaver, then lock, then screen off; one lock path" idle_order
check "kernel messages stay off the login console" quiet_console
check "Grok Bot is a default app on both desktops (module, workspace 3, Super+G, not at login)" grok_bot_wired
check "the Grok Bot binary is never shipped in the repo" grok_bot_not_shipped
check "a session starts on workspace 3, and a reload keeps the workspace in view (#141)" starts_on_workspace_3
check "the Grok Bot updater validates the feed, builds as the user and installs with sudo pacman -U" grok_bot_updater
check "a Grok Bot problem is only a warning" grok_bot_failure_is_soft
check "a hand-copied update-grok-bot is replaced by the demiArch one" grok_bot_adopts_old_updater
check "matugen colors both desktops from the wallpaper, the default one, or the screen" wallpaper_colors
check "both desktops get the plugins, floating adds title bars, all guarded" plugins_ok

# #119: windows whose apps draw their own title bar get no second one from hyprbars. The patched
# hyprbars hides its bar on them (hide_on_csd), turned on in Floating, where the bars are on.
# No per-app no_bar rules.
hyprbars_hides_on_own_titlebars() {
  local patch=$repo/desktops/shared/hypr/patches/hyprbars-hide-on-csd.patch
  local common=$repo/desktops/shared/hypr/mode-common.lua script=$repo/desktops/shared/hypr/plugins.sh
  [[ -s $patch ]] || return 1
  grep -q 'plugin:hyprbars:hide_on_csd' "$patch" && grep -q 'mostRecentlyRequested' "$patch" || return 1
  grep -q 'diff --git a/hyprbars/' "$patch" || return 1
  grep -q 'patch_source "$name" "$src"' "$script" && grep -q 'reset -q --hard HEAD' "$script" || return 1
  grep -q "printf 'patch=%s %s" "$script" || return 1
  # Enabled whenever hyprbars is turned on (controlled by the Title bars setting).
  sed -n '/^  if hyprbars_enabled then$/,/^  else$/p' "$common" | grep -q 'hide_on_csd = true' || return 1
  ! grep -rq 'hyprbars:no_bar' "$repo/desktops/shared/hypr/rules.lua" || return 1
}
check "hyprbars leaves out windows that draw their own title bar (#119)" hyprbars_hides_on_own_titlebars

# #315: the magic-lamp capture includes the title bar the patched hyprbars reports.
hyprbars_reports_decorations() {
  local patch=$repo/desktops/shared/hypr/patches/hyprbars-report-decorations.patch
  local script=$repo/desktops/shared/hypr/plugins.sh minimize=$repo/desktops/shared/hypr/minimize.sh
  [[ -s $patch ]] || return 1
  grep -q 'diff --git a/hyprbars/main.cpp' "$patch" || return 1
  grep -q 'registerHyprCtlCommand' "$patch" && grep -q 'hyprbars-decorations' "$patch" || return 1
  # shellcheck disable=SC2016 # literal source text
  grep -qF 'for f in "$patches/$name-"*.patch' "$script" && grep -q 'patch_source "$name" "$src"' "$script" || return 1
  grep -q "printf 'patch=%s %s" "$script" || return 1
  grep -q 'hyprctl hyprbars-decorations' "$minimize"
}
check "hyprbars reports window decorations for the magic-lamp capture (#315)" hyprbars_reports_decorations

# demiarch mode: Floating and Tiling are two modes of one desktop. The choice is kept in
# ~/.local/state/demiarch/desktop-mode; switching reloads Hyprland, moves open windows between
# floating and tiled, and refreshes the bar's mode button (SIGRTMIN+9) without restarting Waybar.
mode_stubs() {
  local s=$work/mode-stubs
  mkdir -p "$s" "$work/mode-home/.config/hypr"
  cat > "$s/hyprctl" <<'EOF'
#!/usr/bin/env bash
echo "hyprctl $*" >> "$MODE_CALLS"
[[ $1 == clients ]] && cat "$MODE_CLIENTS"
exit 0
EOF
  cat > "$s/pkill" <<'EOF'
#!/usr/bin/env bash
echo "pkill $*" >> "$MODE_CALLS"
exit 0
EOF
  chmod +x "$s/hyprctl" "$s/pkill"
  printf '%s\n' '[{"address":"0xaaa","floating":false,"mapped":true},{"address":"0xbbb","floating":true,"mapped":true}]' \
    > "$work/mode-clients.json"
}
mode_fresh() {  # PROFILE: a home whose install started in PROFILE, with no saved mode
  mode_stubs
  rm -rf "$work/mode-home/.local"
  ln -sfn "$repo/desktops/$1/mode.lua" "$work/mode-home/.config/hypr/mode.lua"
  : > "$work/mode-calls"
}
mode_run() {
  env PATH="$work/mode-stubs:$PATH" HOME="$work/mode-home" DEMIARCH_ROOT="$repo" \
    XDG_CONFIG_HOME="$work/mode-home/.config" XDG_STATE_HOME="$work/mode-home/.local/state" \
    MODE_CALLS="$work/mode-calls" MODE_CLIENTS="$work/mode-clients.json" \
    HYPRLAND_INSTANCE_SIGNATURE="${MODE_HYPR-test}" "$repo/tools/mode" "$@" 2>&1
}
mode_saved() { cat "$work/mode-home/.local/state/demiarch/desktop-mode" 2>/dev/null; }

mode_status_and_toggle() {
  mode_fresh tiling
  [[ $(mode_run status) == tiling && $(mode_run) == tiling ]] || return 1
  mode_run status --waybar | jq -e '.class == "tiling" and (.tooltip | test("Switch to floating"))' >/dev/null || return 1
  [[ $(mode_run toggle) == floating && $(mode_saved) == floating ]] || return 1
  grep -qx 'hyprctl reload' "$work/mode-calls" || return 1
  grep -qF 'hyprctl dispatch hl.dsp.window.float({ action = "set", window = "address:0xaaa" })' "$work/mode-calls" || return 1
  ! grep -q 'address:0xbbb' "$work/mode-calls" || return 1
  grep -q '^pkill -RTMIN+9 -f -u [0-9]* demiarch-bar' "$work/mode-calls" || return 1
  ! grep -qE 'pkill -(x|-exact)|(^| )kill ' "$work/mode-calls" || return 1
  : > "$work/mode-calls"
  [[ $(mode_run toggle) == tiling && $(mode_saved) == tiling ]] || return 1
  grep -qF 'action = "unset", window = "address:0xbbb"' "$work/mode-calls" || return 1
  ! grep -q 'address:0xaaa' "$work/mode-calls"
}

mode_set_and_persist() {
  mode_fresh floating
  [[ $(mode_run status) == floating ]] || return 1
  [[ $(mode_run tiling) == tiling && $(mode_saved) == tiling ]] || return 1
  # The saved choice wins over the install's own mode, also for a later status.
  [[ $(mode_run status) == tiling ]] || return 1
  mode_run status --waybar | jq -e '.class == "tiling"' >/dev/null || return 1
  [[ $(mode_run standard) == floating && $(mode_saved) == floating ]] || return 1
  ! mode_run sideways >/dev/null 2>&1 || return 1
  # Outside Hyprland the choice is only saved.
  : > "$work/mode-calls"
  MODE_HYPR='' mode_run toggle >/dev/null || return 1
  [[ $(mode_saved) == tiling ]] && ! grep -q hyprctl "$work/mode-calls"
}

mode_wired() {
  [[ -x $repo/tools/mode ]] || return 1
  grep -q '^# summary: ' "$repo/tools/mode" || return 1
  local common=$repo/desktops/shared/hypr/mode-common.lua
  grep -q 'hl.bind("SUPER + ALT + M", hl.dsp.exec_cmd("demiarch mode toggle"))' "$common" || return 1
  grep -q 'demiarch/desktop-mode' "$common" || return 1
  for d in floating tiling; do
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/mode-common.lua:hypr/mode-common.lua "* ]] || return 1
    grep -q 'mode-common.lua' "$repo/desktops/$d/mode.lua" || return 1
    grep -q 'Super + Alt + M' "$repo/desktops/$d/cheatsheet.txt" || return 1
    grep -q 'demiarch mode' "$repo/desktops/$d/cheatsheet.txt" || return 1
  done
  python3 -m json.tool "$repo/desktops/shared/swaync/config.json" >/dev/null
}
check "no front-end app opens at login (Grok Bot, plugins offer)" no_gui_app_at_login
check "demiarch mode: status, toggle, window switching and bar refresh" mode_status_and_toggle
check "demiarch mode: floating/tiling are saved and win over the install's mode" mode_set_and_persist

# standard is the old name of floating and still works.
standard_means_floating() {
  [[ $(desktop_profile_name standard) == floating ]] \
    && [[ $(desktop_profile_get standard title) == "Floating starting mode" ]] \
    && desktop_profile_ready standard >/dev/null || return 1
  # A saved desktop-mode of standard is read as floating, and is not rewritten by status.
  mode_fresh floating
  mkdir -p "$work/mode-home/.local/state/demiarch"
  printf '%s\n' standard > "$work/mode-home/.local/state/demiarch/desktop-mode"
  [[ $(mode_run status) == floating && $(mode_saved) == standard ]] || return 1
  # From Tiling, demiarch mode standard switches to Floating and saves floating.
  [[ $(mode_run tiling) == tiling && $(mode_saved) == tiling ]] || return 1
  [[ $(mode_run standard) == floating && $(mode_saved) == floating ]] || return 1
  # An old mode.lua link into desktops/standard is the floating desktop.
  mode_fresh floating
  ln -sfn "/usr/local/lib/demiarch/desktops/standard/mode.lua" "$work/mode-home/.config/hypr/mode.lua"
  [[ $(mode_run status) == floating ]]
}
check "the old name standard still works and means floating" standard_means_floating
check "the shared desktop is linked, bound to Super+Alt+M and on both cheatsheets" mode_wired

# The Waybar mode pill icons are UTF-8 bytes whatever the locale (demiArch #232). Under LC_ALL=C
# or POSIX, bash leaves $'\u...' escapes as the literal text \uF00A / \uF2D0.
mode_waybar_icons_utf8() {  # LOCALE
  local out text
  mode_fresh tiling
  out=$(LC_ALL=$1 mode_run status --waybar) || return 1
  [[ $out != *'\u'* ]] || return 1
  text=$(jq -r .text <<< "$out") || return 1
  [[ $text == $'\xef\x80\x8a' && $(jq -r .class <<< "$out") == tiling ]] || return 1
  printf '%s' "$out" | iconv -f UTF-8 -t UTF-8 >/dev/null || return 1
  mode_fresh floating
  out=$(LC_ALL=$1 mode_run status --waybar) || return 1
  [[ $out != *'\u'* ]] || return 1
  text=$(jq -r .text <<< "$out") || return 1
  [[ $text == $'\xef\x8b\x90' && $(jq -r .class <<< "$out") == floating ]] || return 1
  printf '%s' "$out" | iconv -f UTF-8 -t UTF-8 >/dev/null
}
check "demiarch mode: the Waybar mode pill icons are UTF-8 bytes under LC_ALL=C (#232)" mode_waybar_icons_utf8 C
check "demiarch mode: the Waybar mode pill icons are UTF-8 bytes under LC_ALL=POSIX (#232)" mode_waybar_icons_utf8 POSIX
check "demiarch mode: the Waybar mode pill icons are UTF-8 bytes under LC_ALL=C.UTF-8 (#232)" mode_waybar_icons_utf8 C.UTF-8

# Switching into Floating mode sizes the windows it floats (#65). Hyprland gives a window that
# opened tiled its requested or tiled size when it floats, which is huge on a 4K screen and can
# be bigger than a scaled screen; the standard-size rule only applies to windows as they open.
# Floated windows get 62% x 68% of their monitor's logical size, capped at 1600x1000 and at the
# work area (bars excluded), centred there and cascaded per monitor. Windows already floating,
# fullscreen, pinned or on a special workspace are left alone.
mode_hyprctl_stateful() {
  cat > "$work/mode-stubs/hyprctl" <<'EOF'
#!/usr/bin/env bash
echo "hyprctl $*" >> "$MODE_CALLS"
if [[ $1 == clients ]]; then cat "$MODE_CLIENTS"
elif [[ $1 == monitors ]]; then cat "$MODE_MONITORS"
elif [[ $1 == dispatch && $2 == *float* && $2 == *'"set"'* && $2 =~ address:(0x[0-9a-f]+) ]]; then
  jq --arg a "${BASH_REMATCH[1]}" 'map(if .address == $a then .floating = true else . end)'     "$MODE_CLIENTS" > "$MODE_CLIENTS.new" && mv "$MODE_CLIENTS.new" "$MODE_CLIENTS"
fi
exit 0
EOF
  chmod +x "$work/mode-stubs/hyprctl"
}
mode_sizing_clients() {  # JSON clients, JSON monitors
  mode_fresh tiling
  mode_hyprctl_stateful
  printf '%s\n' "$1" > "$work/mode-clients.json"
  printf '%s\n' "$2" > "$work/mode-monitors.json"
}
mode_sizing_run() {
  env PATH="$work/mode-stubs:$PATH" HOME="$work/mode-home" DEMIARCH_ROOT="$repo" \
    MODE_CALLS="$work/mode-calls" MODE_CLIENTS="$work/mode-clients.json" MODE_MONITORS="$work/mode-monitors.json" \
    HYPRLAND_INSTANCE_SIGNATURE=test "$repo/tools/mode" standard >/dev/null 2>&1
}
mode_sizing_calls() { grep '^hyprctl dispatch hl.dsp.window.\(resize\|move\)' "$work/mode-calls" | sed 's/^hyprctl dispatch //'; }
mode_win() {  # ADDR FLOATING MONITOR [jq extra]
  printf '{"address":"%s","floating":%s,"mapped":true,"fullscreen":0,"pinned":false,"monitor":%s,"workspace":{"id":1,"name":"1"}%s}'     "$1" "$2" "$3" "${4:-}"
}

mode_sizes_4k_scaled() {
  # 4K at scale 1.5: logical 2560x1440. Top bar reserved 40, bottom bar 48.
  local mons='[{"id":0,"x":0,"y":0,"width":3840,"height":2160,"scale":1.5,"transform":0,"reserved":[0,40,0,48]}]'
  mode_sizing_clients "[$(mode_win 0xa1 false 0),$(mode_win 0xa2 false 0),$(mode_win 0xb1 true 0),$(mode_win 0xc1 false 0 ',"fullscreen":2'),$(mode_win 0xd1 false 0 ',"pinned":true')]" "$mons"
  mode_sizing_run || return 1
  # 0.62 * 2560 = 1587, 0.68 * 1440 = 979. Work area y 40, height 1352: centred y = 40 + (1352-979)/2.
  local want=$'hl.dsp.window.resize({ x = 1587, y = 979, window = "address:0xa1" })
'
  want+=$'hl.dsp.window.move({ x = 486, y = 226, window = "address:0xa1" })
'
  want+=$'hl.dsp.window.resize({ x = 1587, y = 979, window = "address:0xa2" })
'
  want+=$'hl.dsp.window.move({ x = 518, y = 258, window = "address:0xa2" })'
  [[ $(mode_sizing_calls) == "$want" ]] || { mode_sizing_calls; return 1; }
  grep -qF 'float({ action = "set", window = "address:0xa1" })' "$work/mode-calls"
}

mode_sizes_4k_unscaled_capped() {
  # 4K at scale 1: 62% would be 2380 wide, so the 1600x1000 cap applies.
  mode_sizing_clients "[$(mode_win 0xa1 false 0)]"     '[{"id":0,"x":0,"y":0,"width":3840,"height":2160,"scale":1,"transform":0,"reserved":[0,0,0,0]}]'
  mode_sizing_run || return 1
  [[ $(mode_sizing_calls) == $'hl.dsp.window.resize({ x = 1600, y = 1000, window = "address:0xa1" })
hl.dsp.window.move({ x = 1120, y = 580, window = "address:0xa1" })' ]] || { mode_sizing_calls; return 1; }
}

mode_sizes_small_and_rotated_monitors() {
  # Two monitors: a 1366x768 laptop panel, and a 4K portrait one (transform 1) at scale 2 on its
  # right (logical 1080x1920). Each window is sized for its own monitor; the small panel's work
  # area (728 tall after bars) limits nothing here, 0.68 * 768 = 522.
  local mons='[{"id":0,"x":0,"y":0,"width":1366,"height":768,"scale":1,"transform":0,"reserved":[0,40,0,0]},'
  mons+='{"id":1,"x":1366,"y":0,"width":3840,"height":2160,"scale":2,"transform":1,"reserved":[0,40,0,48]}]'
  mode_sizing_clients "[$(mode_win 0xa1 false 0),$(mode_win 0xa2 false 1),$(mode_win 0xe1 false 0 ',"workspace":{"id":-99,"name":"special:minimized"}')]" "$mons"
  mode_sizing_run || return 1
  # laptop: 0.62*1366 = 846, 0.68*768 = 522; x = (1366-846)/2 = 260, y = 40 + (728-522)/2 = 143
  # portrait: logical 1080x1920; 0.62*1080 = 669, 0.68*1920 = 1305 > 1000 -> 1000
  #   x = 1366 + (1080-669)/2 = 1571, y = 40 + (1832-1000)/2 = 456
  local want=$'hl.dsp.window.resize({ x = 846, y = 522, window = "address:0xa1" })
'
  want+=$'hl.dsp.window.move({ x = 260, y = 143, window = "address:0xa1" })
'
  want+=$'hl.dsp.window.resize({ x = 669, y = 1000, window = "address:0xa2" })
'
  want+=$'hl.dsp.window.move({ x = 1571, y = 456, window = "address:0xa2" })'
  [[ $(mode_sizing_calls) == "$want" ]] || { mode_sizing_calls; return 1; }
  # Switching back to Tiling never resizes.
  : > "$work/mode-calls"
  env PATH="$work/mode-stubs:$PATH" HOME="$work/mode-home" DEMIARCH_ROOT="$repo" \
    MODE_CALLS="$work/mode-calls" MODE_CLIENTS="$work/mode-clients.json" MODE_MONITORS="$work/mode-monitors.json" \
    HYPRLAND_INSTANCE_SIGNATURE=test "$repo/tools/mode" tiling >/dev/null 2>&1 || return 1
  [[ -z $(mode_sizing_calls) ]]
}
check "Floating mode: floated windows get a sensible size on a scaled 4K monitor" mode_sizes_4k_scaled
check "Floating mode: floated windows are capped so they are not giant on an unscaled 4K monitor" mode_sizes_4k_unscaled_capped
check "Floating mode: each monitor's logical size, scale and rotation count; Tiling never resizes" mode_sizes_small_and_rotated_monitors

# Minimized windows stay on their workspace and in its taskbar (demiArch #19): minimize.sh is
# linked into ~/.config/hypr for both installs, and the keys, the hyprbars button, the
# window.minimize event and taskbar clicks all go through it instead of special:minimized.
minimized_taskbar_wired() {
  local d common=$repo/desktops/shared/hypr/mode-common.lua
  [[ -x $repo/desktops/shared/hypr/minimize.sh && -x $repo/tests/test-minimize.sh ]] || return 1
  for d in floating tiling; do
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/minimize.sh:hypr/minimize.sh "* ]] || return 1
  done
  grep -q 'name = "floating-minimized"' "$common" || return 1
  grep -q 'match = { tag = "demiarch-minimized" }' "$common" || return 1
  grep -q 'opacity = "0"' "$common" || return 1
  ! grep -q 'hl.bind("SUPER + down", hl.dsp.exec_cmd(minimize_sh .. " minimize"))' "$common" || return 1
  ! grep -v '^\s*--' "$common" | grep -q 'show-desktop' || return 1
  grep -q 'action = minimize_sh .. " minimize" })' "$common" || return 1
  grep -q 'minimize.sh adopt' "$common" || return 1
  ! grep -v '^\s*--' "$common" | grep -q 'special:minimized' || return 1
  ! grep -q 'hl.on("window.active", restore)' "$common" || return 1
  grep -q 'minimize_sh" --keep-cursor restore' "$repo/desktops/shared/waybar/taskbar.sh" || return 1
  grep -q 'demiarch-minimized' "$repo/desktops/shared/waybar/taskbar.sh" || return 1
  ! grep -q 'special:minimized", follow' "$repo/desktops/shared/waybar/taskbar.sh" || return 1
}
check "minimized windows: minimize.sh is linked and wired into the keys, hyprbars and the taskbar" minimized_taskbar_wired

# Super+D opens the file manager and Super+E toggles floating on the active window (#385).
# Super+D no longer shows the minimized windows, and has no replacement binding yet.
super_d_e_keybinds() {
  local d common=$repo/desktops/shared/hypr/mode-common.lua
  grep -q 'hl.bind("SUPER + D", hl.dsp.exec_cmd(files_command))' "$common" && grep -q 'files_command = hypr .. "app-open.sh --keybind files"' "$common" || return 1
  grep -q 'hl.bind("SUPER + E", hl.dsp.window.float({ action = "toggle" }))' "$common" || return 1
  grep -q 'hl.bind("SUPER + V", hl.dsp.window.float({ action = "toggle" }))' "$common" || return 1
  ! grep -q 'hl.bind("SUPER + E", hl.dsp.exec_cmd("nautilus"))' "$common" || return 1
  [[ $(grep -c 'hl.bind("SUPER + D"' "$common") == 1 ]] || return 1
  [[ $(grep -c 'hl.bind("SUPER + E"' "$common") == 1 ]] || return 1
  for d in floating tiling; do
    grep -q 'Super + D          open the file manager' "$repo/desktops/$d/cheatsheet.txt" || return 1
    grep -q 'Super + E          toggle floating on the active window' "$repo/desktops/$d/cheatsheet.txt" || return 1
    ! grep -q 'show or hide the minimized windows' "$repo/desktops/$d/cheatsheet.txt" || return 1
  done
}
check "Super+D opens the file manager and Super+E toggles floating (#385)" super_d_e_keybinds

# GNOME Files shows video thumbnails only when a video thumbnailer is installed (#460).
# ffmpegthumbnailer registers .mp4, .mov, .mkv and .webm and brings ffmpeg for decoding.
files_video_thumbnailer() {
  local pkgs
  pkgs=$(sed -n 's/^repo="\(.*\)"$/\1/p' "$repo/packages/nautilus.conf")
  [[ " $pkgs " == *" nautilus "* && " $pkgs " == *" ffmpegthumbnailer "* ]]
}
check "Files: the nautilus module installs ffmpegthumbnailer for video thumbnails (#460)" files_video_thumbnailer

# Super+arrows move/swap the active window; Super+A cycles outputs; Super+Alt+A opens Sound (#385).
super_arrows_and_audio_keybinds() {
  local d common=$repo/desktops/shared/hypr/mode-common.lua binds=$repo/desktops/shared/hypr/binds.lua
  local dir key
  for key in left down up right; do
    case $key in left) dir=l ;; down) dir=d ;; up) dir=u ;; right) dir=r ;; esac
    grep -qF "hl.bind(\"SUPER + $key\", hl.dsp.window.move({ direction = \"$dir\" }))" "$common" || return 1
    [[ $(grep -cF "hl.bind(\"SUPER + $key\"" "$common") == 1 ]] || return 1
  done
  ! grep -q 'hl.bind("SUPER + up", hl.dsp.window.fullscreen' "$common" || return 1
  ! grep -q 'hl.bind("SUPER + down", hl.dsp.exec_cmd(minimize_sh' "$common" || return 1
  grep -q 'hl.bind("SUPER + A", hl.dsp.exec_cmd(hypr .. "sound.sh cycle-output"))' "$binds" || return 1
  grep -q 'hl.bind("SUPER + ALT + A", hl.dsp.exec_cmd(hypr .. "settings.sh window sound"))' "$binds" || return 1
  ! grep -q 'hl.bind("SUPER + A", hl.dsp.exec_cmd(hypr .. "sound.sh"))' "$binds" || return 1
  for d in floating tiling; do
    grep -q 'Super + arrows     move the window in that direction' "$repo/desktops/$d/cheatsheet.txt" || return 1
    ! grep -q 'Super + Up         maximize the window' "$repo/desktops/$d/cheatsheet.txt" || return 1
    ! grep -q 'Super + Down       minimize the window' "$repo/desktops/$d/cheatsheet.txt" || return 1
    grep -q 'Super + A          switch to the next audio output' "$repo/desktops/$d/cheatsheet.txt" || return 1
    grep -q 'Super + Alt + A    sound settings' "$repo/desktops/$d/cheatsheet.txt" || return 1
  done
}
check "Super+arrows move windows, Super+A cycles outputs, Super+Alt+A opens Sound (#385)"   super_arrows_and_audio_keybinds
check "minimized windows: minimize, restore, show-desktop, adopt and taskbar clicks (mock hyprctl)" \
  bash "$repo/tests/test-minimize.sh"

# Taskbar clicks focus without moving the cursor; Super+H/J/K/L still warp (#168).
taskbar_click_keeps_cursor() {
  local tb=$repo/desktops/shared/waybar/taskbar.sh
  local common=$repo/desktops/shared/hypr/mode-common.lua
  grep -q 'hyprctl -j cursorpos' "$tb" || return 1
  grep -q 'hl.dsp.cursor.move' "$tb" || return 1
  grep -q 'save_cursor' "$tb" && grep -q 'restore_cursor' "$tb" || return 1
  grep -q 'no_warps = true' "$common" || return 1
  grep -qF 'hl.bind("SUPER + H", function() focus_dir_and_warp("l") end)' "$common" || return 1
  grep -qF 'hl.bind("SUPER + J", function() focus_dir_and_warp("d") end)' "$common" || return 1
  grep -qF 'hl.bind("SUPER + K", function() focus_dir_and_warp("u") end)' "$common" || return 1
  grep -qF 'hl.bind("SUPER + L", function() focus_dir_and_warp("r") end)' "$common" || return 1
}
check "taskbar clicks keep the cursor; Super+H/J/K/L still focus by direction (#168)" \
  taskbar_click_keeps_cursor

# Display settings for resolution, refresh rate and scale (demiArch #27): the dA button opens
# the Settings window (settings.sh window, which shows Display settings from the settings-apps
# registry, demiArch #34), display.sh is linked for both
# installs, and hyprland.lua loads the account's own display.lua right after hardware.lua.
display_settings_wired() {
  local d entry=$repo/desktops/shared/hypr/hyprland.lua
  [[ -x $repo/desktops/shared/hypr/display.sh && -x $repo/desktops/shared/hypr/settings.sh ]] || return 1
  [[ -x $repo/tests/test-display.sh ]] || return 1
  for d in floating tiling; do
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/settings.sh:hypr/settings.sh "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/display.sh:hypr/display.sh "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/displays.py:hypr/displays.py "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " != *"display.lua"* ]] || return 1
  done
  # Run the dA button's own click handler and follow the command it starts.
  PYTHONDONTWRITEBYTECODE=1 python3 - "$repo/desktops/shared/hypr" <<'PY' || return 1
import ast
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

hypr = sys.argv[1]
with open(os.path.join(hypr, "demiarch-bar.py"), encoding="utf-8") as fh:
    tree = ast.parse(fh.read())
handlers = []
for node in ast.walk(tree):
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "connect" and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "settings_btn" and len(node.args) == 2
            and isinstance(node.args[0], ast.Constant) and node.args[0].value == "clicked"):
        handlers.append(node.args[1])
assert len(handlers) == 1, handlers

with tempfile.TemporaryDirectory() as tmp:
    config = os.path.join(tmp, ".config")
    bindir = os.path.join(tmp, "bin")
    os.makedirs(config)
    os.makedirs(bindir)
    os.symlink(hypr, os.path.join(config, "hypr"))
    log = os.path.join(tmp, "window-calls.jsonl")
    mock = os.path.join(bindir, "python3")
    with open(mock, "w", encoding="utf-8") as fh:
        fh.write("#!" + sys.executable + "\nimport json, os, sys\n"
                 "with open(os.environ['WINDOW_CALLS'], 'a') as f:\n"
                 "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n")
    os.chmod(mock, 0o755)
    env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=config, XDG_RUNTIME_DIR=tmp,
               PATH=bindir + os.pathsep + os.environ["PATH"], WINDOW_CALLS=log)
    launched = []
    # The dA button dismisses the tray menu, then starts the command detached.
    class Bar:
        def _launch_bar_cmd(self, cmd):
            launched.append(cmd)

    scope = {
        "os": os, "config_home": lambda: config,
        "_spawn_detached": launched.append, "self": Bar(),
    }
    handler = eval(compile(ast.Expression(handlers[0]), "demiarch-bar.py", "eval"), scope)
    handler()
    settings = os.path.join(config, "hypr", "settings.sh")
    assert launched == [[settings, "window"]], launched
    subprocess.run(["bash", *launched[0]], env=env, check=True, timeout=20)

    # Older dA button commands still open the same window; Displays opens its own page.
    for args in (["--anchor", "northwest"], ["window", "display-settings"],
                 ["launch", "display-settings"]):
        subprocess.run(["bash", settings, *args], env=env, check=True, timeout=20)
    with open(log, encoding="utf-8") as fh:
        calls = [json.loads(line) for line in fh]
    window = os.path.join(os.path.realpath(hypr), "settings-window.py")
    assert calls == [[window], [window], [window, "display-settings"],
                     [window, "display-settings"]], calls

loader = importlib.machinery.SourceFileLoader("display_check_settings_window", os.path.join(hypr, "settings-window.py"))
spec = importlib.util.spec_from_loader(loader.name, loader)
sw = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = sw
loader.exec_module(sw)
assert sw.page_for_id("display-settings") == "displays"
assert sw.EMBEDDED["displays"][0] == "displays.py"
PY
  grep -q '^X-demiArch-Action=display.sh$' "$repo/desktops/shared/settings-apps/demiarch-display-settings.desktop" || return 1
  grep -q 'settings-apps' "$repo/desktops/shared/hypr/settings.sh" || return 1
  grep -q 'cheatsheet.txt' "$repo/desktops/shared/hypr/settings.sh" || return 1
  [[ $(grep -n -A3 '^require("hardware")' "$entry" | grep -c 'pcall(require, "display")') == 1 ]] || return 1
  grep -q 'hyprctl eval' "$repo/desktops/shared/hypr/display.sh" || return 1
  ! grep -v '^[[:space:]]*#' "$repo/desktops/shared/hypr/display.sh" | grep -q 'hyprctl keyword' || return 1
  shellcheck "$repo/desktops/shared/hypr/display.sh" "$repo/desktops/shared/hypr/settings.sh"
}
check "display settings: dA Settings window, display.sh linked, display.lua loaded after hardware" \
  display_settings_wired
check "display settings: modes, live apply, persistence, revert and reset (mock hyprctl and rofi)" \
  bash "$repo/tests/test-display.sh"

# Settings Hub and Everything Launcher (demiArch #34 and #33): the shared registry of settings
# apps, the dA Settings Hub, and the links that put the settings apps in the main launcher.
check "settings hub and launcher: registry, dA Settings Hub and launcher links (mock rofi, ghostty and display.sh)" \
  bash "$repo/tests/test-settings-hub.sh"
# Screensaver settings (demiArch #157): the Screensaver settings app in the registry, the
# command line and saved settings, and the hypridle config written from them (mocked).
check "screensaver settings: command line, saved settings, generated hypridle config and hub entry (mocked)" \
  bash "$repo/tests/test-screensaver-settings.sh"
# Screensaver terminal scrolling (demiArch #194): the screensaver Ghostty hides its scrollbar
# and keeps no scrollback, through flags on its own command line only (mocked).
check "screensaver terminal: no scrollbar and no scrollback, normal terminal config untouched (mocked)" \
  bash "$repo/tests/test-screensaver-scroll-194.sh"
# Screensaver with rofi open, fullscreen, cursor restore and mouse dismiss (demiArch #280):
# rofi is closed (SIGKILL when it ignores SIGTERM), the screensaver windows are made fullscreen
# and focused, the cursor is restored on exit, and mouse movement ends it (mocked).
check "screensaver with rofi, fullscreen, cursor restore and mouse dismiss (mocked)" \
  bash "$repo/tests/test-screensaver-rofi-280.sh"
# Screensaver always floating (demiArch #379): the screensaver window rule floats the
# screensaver in both modes, and start, preview and run float every screensaver window before
# making it fullscreen, so closing it does not reflow tiled windows in Tiling mode (mocked).
check "screensaver always floating, so tiled windows do not reflow (mocked)" \
  bash "$repo/tests/test-screensaver-float-379.sh"
# Screensaver slideshow (demiArch #599): mode setting and display-only rotation pictures.
check "screensaver slideshow: mode, rotation pictures, display only and dismissal" python3 "$repo/tests/test-screensaver-slideshow-599.py"
# Startup manager (demiArch #162): the Startup settings app in the registry, the command line
# and saved list, launching each item onto its chosen workspace, the dry run, and the last action.
check "startup manager: command line, saved items, workspace launch, dry run and hub entry (mocked)" \
  bash "$repo/tests/test-startup.sh"
# Login loading screen and startup apps (demiArch #243): apply --login waits for the imported
# environment, the dark theme and the portal (in test-startup.sh), and the loading screen waits
# for enabled Startup Manager app windows.
check "loading screen: waits for enabled Startup Manager app windows, ignores Startup commands (#243, mocked)"   bash "$repo/tests/test-loading-startup-243.sh"
# The bar's update counter counts only published demiArch releases behind the installed one
# (demiArch #35); the pacman and vetted AUR counts stay in the tooltip.
check "update counter: demiArch releases behind on the badge, package breakdown in the tooltip (mocked)" \
  bash "$repo/tests/test-updates.sh"
# The update window's end prompt (demiArch #272, #38): the user types exit, logout or reboot;
# Enter alone or anything else asks again, and end of input or non-TTY stdin ends it (mocked).
check "update end prompt: typed exit, logout and reboot (#272, #38, mocked)" \
  bash "$repo/tests/test-update-finish-272.sh"

# Wallpaper Manager (demiArch #32): registered in settings-apps, linked in both desktop
# profiles, non-fullscreen rofi with backdrop, and ShellCheck-clean.
wallpaper_manager_wired() {
  local d
  [[ -x $repo/desktops/shared/hypr/wallpaper-manager.sh && -x $repo/desktops/shared/hypr/wallpaper.sh ]] || return 1
  [[ -x $repo/tests/test-wallpaper.sh ]] || return 1
  for d in floating tiling; do
    [[ " $(desktop_profile_links "$d") " == *" shared/hypr/wallpaper-manager.sh:hypr/wallpaper-manager.sh "* ]] || return 1
  done
  desktop-file-validate "$repo/desktops/shared/settings-apps/demiarch-wallpaper-manager.desktop" || return 1
  grep -q '^X-demiArch-Action=wallpaper-manager.sh$' "$repo/desktops/shared/settings-apps/demiarch-wallpaper-manager.desktop" || return 1
  shellcheck -S warning "$repo/desktops/shared/hypr/wallpaper-manager.sh" "$repo/desktops/shared/hypr/wallpaper.sh"
}
check "wallpaper manager: settings-apps entry, linked in both profiles, ShellCheck clean" \
  wallpaper_manager_wired
check "wallpaper manager: enabled/ rotation toggles, image/video preview, rofi UI (mocked)" \
  bash "$repo/tests/test-wallpaper.sh"

# GTK colors (demiArch #210): GTK3 gets its own matugen template without the :root block and
# CSS Color 4 syntax, and GTK3 loads the rendered gtk-3.0/gtk.css with zero parsing warnings.
check "GTK colors: GTK3 gtk.css from matugen parses with zero warnings, GTK4 keeps :root (#210)" \
  bash "$repo/tests/test-gtk-css.sh"

# GTK context menus and file pickers (demiArch #189): Waybar tray menus, the matugen GTK3/GTK4
# stylesheets and the dark GTK settings.ini defaults follow the dark matugen theme.
check "GTK menus and file pickers: Waybar tray menus, matugen GTK styles and dark settings (#189)" \
  bash "$repo/tests/test-gtk-menu-theme-189.sh"

# Video wallpapers play with mpvpaper (demiArch #61). mpvpaper is only in the AUR, so the
# matugen module lists it as a vetted AUR package, with mpv for its libmpv. Both desktops use
# the matugen module, so a fresh install and every converge (demiarch update) install it.
video_wallpapers_get_mpvpaper() {
  local name
  for name in floating tiling; do
    [[ " $(desktop_profile_modules "$name") " == *" matugen "* ]] || return 1
  done
  [[ " $(module_get matugen aur) " == *" mpvpaper "* ]] || return 1
  [[ " $(module_get matugen repo) " == *" mpv "* ]] || return 1
  [[ $(aur_vetted_maintainer mpvpaper) == TrialnError ]]
}
check "video wallpapers: mpvpaper (vetted AUR) and mpv are in the matugen module of both desktops" \
  video_wallpapers_get_mpvpaper

# The Waybar clock locale helper (demiArch #49): clock-locale.sh still reports the locale format,
# and since #282 its render passes the two-card config through when bar.sh starts Waybar.
check "clock locale: demiarch-bar clock cards stay English and 24 hour, bar.sh starts it (mocked)" \
  bash "$repo/tests/test-clock-locale.sh"

# The top centre clock pill is a date card and a time card (demiArch #282).
check "clock cards: ordinal date 1 to 31, 24 hour HH:MM:SS, demiarch-bar layout and profile links (#282)" \
  bash "$repo/tests/test-clock-cards-282.sh"

# Clicking the clock opens a GTK3 calendar and clock panel (demiArch #123).
check "calendar panel: clock click, locale week, live matugen colors and toggle (mocked)" \
  bash "$repo/tests/test-calendar-panel.sh"

# Notifications (demiArch #64, #287): swaync popups sit in the bottom right corner by default
# (#287; centred at the top before), while the control
# center stays bottom right by its bar button. Layer stack: wallpaper (background) < Waybar
# (bottom) < windows < swaync popups (overlay), so floating windows cover the bars and popups
# cover windows. The control center, rofi and its backdrop keep their layers: the backdrop on
# the top layer, between the bars and rofi (overlay).
swaync_top_center_layering_ok() {
  local rules=$repo/desktops/shared/hypr/rules.lua bar=$repo/desktops/shared/hypr/demiarch-bar.py
  python3 - "$repo/desktops/shared/swaync/config.json" <<'PY' || return 1
import json, sys
nc = json.load(open(sys.argv[1]))
assert nc["positionX"] == "right" and nc["positionY"] == "bottom", "popups bottom right (#287)"
assert nc.get("control-center-positionX", nc["positionX"]) == "right", "control center stays right"
assert nc.get("control-center-positionY", nc["positionY"]) == "bottom", "control center stays bottom"
assert nc.get("layer-shell", True) is True, "popups must be layer-shell surfaces"
assert nc.get("layer", "overlay") == "overlay", "popups above windows"
assert nc.get("control-center-layer", "top") in ("top", "overlay"), "control center above windows"
PY
  grep -q 'padding-top: 8px;' "$repo/desktops/shared/swaync/style.css" || return 1
  grep -q 'padding-bottom: 8px;' "$repo/desktops/shared/swaync/style.css" || return 1
  # Hyprland never moves these surfaces to another layer.
  ! grep -Eq 'layer_rule\(\{[^}]*(^|[^a-z_])layer *=' "$rules" || return 1
  grep -q 'namespace = "\^swaync-(control-center|notification-window)\$"' "$rules" || return 1
  # The bar (demiarch-bar) sits on the bottom layer, below windows.
  grep -q 'GtkLayerShell.set_layer(win, GtkLayerShell.Layer.BOTTOM)' "$bar"
}
check "notifications: swaync popups bottom right, bg < the bar (bottom) < windows < popups (overlay) (#64, #287)" \
  swaync_top_center_layering_ok

# Notifications styling (demiArch #121): full demiArch stylesheet for swaync popups and control
# center matching the Waybar pill frame and GTK settings controls, with matugen colors and
# verified symlink + colors.css load path.
swaync_demiarch_styling_ok() {
  local css=$repo/desktops/shared/swaync/style.css
  local colors=$repo/desktops/shared/swaync/colors.css
  local tpl=$repo/desktops/shared/matugen/templates/swaync.css
  local d c
  for d in floating tiling; do
    [[ " $(desktop_profile_links "$d") " == *" shared/swaync/style.css:swaync/style.css "* ]] || return 1
    [[ " $(desktop_profile_links "$d") " == *" shared/swaync/config.json:swaync/config.json "* ]] || return 1
  done
  grep -q 'swaync/colors.css' "$repo/lib/desktop.sh" || return 1
  grep -q "output_path = '~/.config/swaync/colors.css'" "$repo/desktops/shared/matugen/config.toml" || return 1
  for c in surface container text muted primary tertiary urgent; do
    grep -Eq "^@define-color $c #[0-9a-fA-F]{6};$" "$colors" || return 1
    grep -Eq "^@define-color $c \{\{colors\." "$tpl" || return 1
  done
  python3 - "$css" <<'PY' || return 1
import os, re, sys, tempfile
text = open(sys.argv[1], encoding="utf-8").read()
assert '@import "colors.css";' in text
def block(selector):
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", text)
    assert m, f"missing selector {selector}"
    return m.group(1)
cc = block(".control-center")
assert "background: alpha(@surface, 0.88);" in cc
assert "border: 2px solid alpha(@primary, 0.35);" in cc
assert "border-radius: 10px;" in cc
assert "padding: 12px;" in cc
popup = block(".notification-row .notification-background .notification")
assert "background: alpha(@surface, 0.88);" in popup
assert "border: 2px solid alpha(@primary, 0.35);" in popup
assert "border-radius: 10px;" in popup
assert "padding: 8px;" in popup
assert "background: @container;" in text
assert "border: 1px solid alpha(@primary, 0.35);" in text
assert "border-radius: 7px;" in text
assert "background: alpha(@primary, 0.18);" in text
try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
except Exception:
    sys.exit(0)
errors = []
with tempfile.TemporaryDirectory() as d:
    cfg = os.path.join(d, "swaync")
    os.makedirs(cfg)
    with open(os.path.join(cfg, "colors.css"), "w", encoding="utf-8") as fh:
        fh.write("@define-color surface #010203;\n@define-color container #040506;\n")
        fh.write("@define-color text #f1f2f3;\n@define-color muted #808182;\n")
        fh.write("@define-color primary #a1a2a3;\n@define-color tertiary #b1b2b3;\n")
        fh.write("@define-color urgent #c1c2c3;\n")
    os.symlink(os.path.abspath(sys.argv[1]), os.path.join(cfg, "style.css"))
    # style.css imports the panel-offset file that notifications.sh creates at login (#384).
    open(os.path.join(cfg, "demiarch-panel-offset.css"), "w", encoding="utf-8").close()
    p = Gtk.CssProvider()
    p.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
    p.load_from_path(os.path.join(cfg, "style.css"))
    assert not errors, f"CSS parse errors: {errors}"
    assert "rgb(1,2,3)" in p.to_string(), "symlinked style.css must import sibling colors.css"
PY
}
check "notifications: swaync popups and control center use demiArch styling and load shipped files (#121)" \
  swaync_demiarch_styling_ok
# matugen post_hooks (#73): every hook runs under a short timeout, so a reload that waits forever
# (swaync-client -rs without a session bus, as under sudo demiarch update) cannot hang the colors.
matugen_post_hooks_time_out() {
  local matugen_cfg=$repo/desktops/shared/matugen/config.toml post_hooks hook
  post_hooks=$(sed -n "s/^post_hook = '\(.*\)'$/\1/p" "$matugen_cfg")
  [[ -n $post_hooks ]] || return 1
  while IFS= read -r hook; do
    # A hook may group commands: "(timeout 5 a || timeout 5 b || true); timeout 20 c".
    # Every command in it must start with timeout.
    local part
    local -a parts=()
    IFS=';' read -ra parts <<< "$hook"
    for part in "${parts[@]}"; do
      local piece
      local -a pieces=()
      part=${part//||/$'
'}
      part=${part//&&/$'
'}
      while IFS= read -r piece; do
        piece=${piece#"${piece%%[![:space:]]*}"}
        piece=${piece#\(}
        piece=${piece#"${piece%%[![:space:]]*}"}
        piece=${piece%\)}
        piece=${piece%"${piece##*[![:space:]]}"}
        [[ -z $piece || $piece == true ]] && continue
        [[ $piece =~ ^timeout\ [0-9]+\  ]] || { echo "not bounded: $hook"; return 1; }
      done <<< "$part"
    done
  done <<< "$post_hooks"
  grep -q "^post_hook = 'timeout 5 swaync-client -rs " "$matugen_cfg" && grep -q "^post_hook = 'timeout 5 hyprctl reload " "$matugen_cfg"
}
check "matugen: every post_hook is bounded by a timeout, swaync-client and hyprctl included (#73)" \
  matugen_post_hooks_time_out


# Network Manager (demiArch #50): native Python + GTK3 app replacing nmtui, wired into Waybar,
# Settings Hub, both desktop profiles, and Hyprland floating rules.
check "network manager: native GTK3 app, nmcli backend, Waybar + Settings Hub wiring (mocked)" \
  bash "$repo/tests/test-network-manager.sh"

# Bar corner panels (demiArch #122): Network, Sound and Bluetooth opened from the bottom-right
# bar sit in the southeast corner and close on a click outside; Sound and Bluetooth are GTK3
# apps registered in the Settings Hub, replacing pavucontrol and bluetui.
check "bar panels: Network, Sound and Bluetooth corner panels, GTK3 apps, hub + bar wiring (mocked)" \
  bash "$repo/tests/test-bar-panels.sh"

# fastfetch: the Dec 12 config with the dA logo, psy-gradient, bash and nushell integration,
# and the matugen _base.conf palette.
check "fastfetch: dA logo config, psy-gradient fallbacks, bash/nushell banner, profiles and matugen _base.conf" \
  bash "$repo/tests/test-fastfetch.sh"

# Optical S/PDIF (IEC958) default output (demiArch #78): the WirePlumber drop-in lowers the
# priority of alsa_output.*iec958* sinks, the pipewire module links it, and the recovery step
# moves a session stuck on IEC958 off it without touching analog or headless machines.
check "sound: outputs on other card profiles, saved choice, auto HDMI, hotplug watcher (#605, mocked)" \
  bash "$repo/tests/test-sound-outputs-605.sh"
check "sound: IEC958 is not the default output, stuck installs recover on update (#78, mocked)" \
  bash "$repo/tests/test-wireplumber-iec958.sh"


# Papirus-Dark icon theme (demiArch #89): the icons module installs papirus-icon-theme, both
# desktops include it, rofi uses the Papirus-Dark icon theme, and the setup step writes the
# GTK 3/4 icon theme and sets gsettings once, without touching a theme picked by hand.
check "icons: papirus-icon-theme and the Papirus-Dark default icon theme (#89, mocked)"   bash "$repo/tests/test-icon-theme.sh"

# First login after a fresh install (demiArch #144): first-login.sh applies the Papirus-Dark icon
# theme (#142) and builds the Hyprland plugins (#143) on the first login, then loads the plugins;
# later logins only load them. The Setting up screen appears only if the setup is still going.
check "first login: icon theme and Hyprland plugins finished on first login (#144, #142, #143, mocked)"   bash "$repo/tests/test-first-login.sh"

# Steam with Millennium and Material-Theme (demiArch #97): on a fresh install the bootstrap is
# unpacked and Millennium linked before Steam starts, the skin goes to <Steam>/millennium/themes,
# Material-Theme with the matugen colors is turned on once, the watcher re-links after a Steam
# update and ends with Steam, and "prepare" is idempotent and does nothing in a dry run.
check "steam: Millennium hooked from the first start, Material-Theme in millennium/themes (#97, mocked)"   bash "$repo/tests/test-steam.sh"

# Spotify first start (demiArch #96): demiarch-spotify downloads Spotify with
# spotify-launcher --no-exec and seeds an empty prefs file when needed, so the Spicetify
# matugen theme is applied before the very first launch.
check "spotify: Spicetify matugen theme applied on the very first start (#96, mocked)" \
  bash "$repo/tests/test-spotify.sh"

# Hyprland monitor scaling (demiArch #99, #110): with xwayland.force_zero_scaling, xdpi.sh sets
# Xft.dpi to round(96 * scale) of the focused monitor (at Hyprland start, after Display settings
# changes and before Steam starts), and demiarch-spotify starts Spotify with
# --force-device-scale-factor from the focused monitor's scale, unless it is 1 or chosen already.
check "scaling: Xft.dpi for Steam and Spotify follow the Hyprland monitor scale (#99, #110, mocked)" \
  bash "$repo/tests/test-scaling.sh"

# btop full config (demiArch #100): a fresh account gets the full portable btop.conf, an
# untouched old 3-line first copy is upgraded to it, and any other btop.conf is left alone.
check "btop: full portable btop.conf, old 3-line stub upgraded, edited configs kept (#100, mocked)" \
  bash "$repo/tests/test-btop.sh"

# Frozen-screen screenshot: screenshot.sh captures every monitor with grim -o before the
# selection overlay (screenshot-freeze, built from screenshot-freeze.c beside it into
# ~/.local/share/demiarch/screenshot-freeze/) starts, instead of slurp on a live screen. The keys
# still call screenshot.sh, and the overlay is rebuilt only when its source changes.
check "screenshot: screen frozen before selection, overlay built from source (mocked)" \
  bash "$repo/tests/test-screenshot.sh"

# Tested ALA snapshot pinning and package pin list (demiArch #3).
check "snapshot pinning: pacman.conf pin, AUR pins, grok-bot live, auto-downgrade, CLI and bar (#3, mocked)" \
  bash "$repo/tests/test-snapshot.sh"

# Fresh install without rofi (demiArch #148): when pacman fails to install a repository package
# of a module, demiarch install --profile reports it and exits non-zero, instead of printing
# "is installed" and finishing as if it worked.
check "packages: a failed pacman install is reported and fails the profile install (#148, mocked)" \
  bash "$repo/tests/test-rofi-install-148.sh"

# Pacman retries and stale .part files (demiArch #212).
check "packages: pacman retries clear stale .part files, ALA mirror list tries archive.archlinux.org first (#212, mocked)" \
  bash "$repo/tests/test-pacman-part-212.sh"

# pacman.conf permissions (demiArch #213).
check "packages: pacman.conf and snapshot mirror list stay mode 0644 after snapshot/multilib/restore edits (#213, mocked)" \
  bash "$repo/tests/test-pacman-conf-mode-213.sh"

# Waybar restart animation (demiArch #273).
check "Waybar opens and closes with a fade, with slightly slower layer fades (#273)" \
  bash "$repo/tests/test-waybar-restart-animation-273.sh"

printf '\n%d passed, %d failed\n' "$passed" "$failures"
(( failures == 0 ))
