#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2034  # the checks are eval strings, expanded when they run
# Settings Hub and Everything Launcher (demiArch #34 and #33): the shared registry of built-in
# settings apps (shared/settings-apps/*.desktop), the dA Settings Hub (settings.sh) and the
# links into ~/.local/share/applications that put the settings apps in the main app launcher.
# Mock rofi, ghostty and display.sh. No Hyprland, no rofi window.
#
#   core/tests/test-settings-hub.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
shared=$repo/desktops/shared
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
# Named pass_/fail_ because core/lib/common.sh, sourced below, has its own ok().
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

# A copy of the shared desktop, so a test can register a new settings app without touching
# the repo. The scripts find the registry next to their own folder, as in the toolbox.
desk=$work/desktops/shared
mkdir -p "$desk" "$work/bin" "$work/home/.config/hypr" "$work/run" "$work/mock"
cp -r "$shared/hypr" "$shared/settings-apps" "$desk/"
ln -s "$repo/desktops/tiling/cheatsheet.txt" "$work/home/.config/hypr/cheatsheet.txt"
ln -s "$desk/hypr/settings.sh" "$work/home/.config/hypr/settings.sh"
settings=$work/home/.config/hypr/settings.sh

cat > "$work/bin/rofi" <<'MOCK'
#!/usr/bin/env bash
# Mock rofi: logs its arguments and the rows it was given, answers with the next line of
# $MOCK/answers (or fails, as Escape does, when there is none).
cat > "$MOCK/rofi-rows"
printf '%s\n' "$*" >> "$MOCK/rofi-args"
answer=""
if [[ -s $MOCK/answers ]]; then
  answer=$(head -n 1 "$MOCK/answers")
  tail -n +2 "$MOCK/answers" > "$MOCK/answers.next" && mv "$MOCK/answers.next" "$MOCK/answers"
fi
[[ -n $answer ]] || exit 1
printf '%s\n' "$answer"
MOCK
cat > "$work/bin/ghostty" <<'MOCK'
#!/usr/bin/env bash
printf 'ghostty %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$work/bin/pkill" <<'MOCK'
#!/usr/bin/env bash
printf 'pkill %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$work/bin/"*
# The real display.sh opens its own menus; a stand-in records that it was started.
cat > "$desk/hypr/display.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'display.sh %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$desk/hypr/wallpaper-manager.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'wallpaper-manager.sh %s\n' "$*" >> "$MOCK/log"
MOCK
chmod +x "$desk/hypr/display.sh" "$desk/hypr/wallpaper-manager.sh"

export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_RUNTIME_DIR=$work/run
export PATH=$work/bin:$PATH

reset_state() { : > "$MOCK/log"; : > "$MOCK/answers"; : > "$MOCK/rofi-args"; : > "$MOCK/rofi-rows"; }
answers() { printf '%s\n' "$@" > "$MOCK/answers"; }
rows_text() { tr '\0\037' '|' < "$MOCK/rofi-rows"; }

# ─────────────────────────────────────────────────────────────────────── registry ──
check "registry: list shows Keys / Cheatsheet, Display settings, Wallpaper Manager, and Update channel in order, with descriptions and icons" \
  '[[ $(bash "$settings" list) == "$(printf "keys\tKeys / Cheatsheet\tEvery keyboard shortcut of the demiArch desktop\tinput-keyboard\tdemiarch;settings;keys;keybindings;shortcuts;cheatsheet;help;\ndisplay-settings\tDisplay settings\tResolution, refresh rate and scale for each monitor\tpreferences-desktop-display\tdemiarch;settings;display;monitor;screen;resolution;refresh;scale;\nwallpaper-manager\tWallpaper Manager\tToggle wallpapers in rotation and preview them\tpreferences-desktop-wallpaper\tdemiarch;settings;wallpaper;background;rotation;theme;video;\nupdate-channel\tUpdate channel\tFollow the stable releases (main) or the staging branch when updating\tsystem-software-update\tdemiarch;settings;update;channel;staging;debug;release;branch;")" ]]'

registry_valid() {
  local f id
  for f in "$shared"/settings-apps/*.desktop; do
    [[ $(basename "$f") == demiarch-*.desktop ]] || return 1
    desktop-file-validate "$f" || return 1
    grep -q '^X-demiArch-Action=.' "$f" || return 1
    grep -q '^Icon=.' "$f" || return 1
    id=$(basename "$f" .desktop); id=${id#demiarch-}
    grep -qxF "Exec=bash -c \"exec ~/.config/hypr/settings.sh launch $id\"" "$f" || return 1
  done
}
check "registry: every entry is a valid .desktop file named demiarch-ID.desktop, with an action, an icon, and Exec = settings.sh launch ID" \
  registry_valid

reset_state
bash "$settings" launch display-settings
check "registry: launch display-settings starts display.sh" 'grep -qx "display.sh " "$MOCK/log"'
reset_state
bash "$settings" launch keys
check "registry: launch keys opens the cheatsheet of the installed mode (through the ~/.config/hypr link)" \
  'grep -qx "ghostty --class=org.demiarch.float -e less $work/home/.config/hypr/cheatsheet.txt" "$MOCK/log"'
reset_state
bash "$settings" launch no-such-app 2>/dev/null; rc=$?
check "registry: launch of an unknown app fails and starts nothing" '[[ $rc == 1 && ! -s $MOCK/log ]]'
bash "$settings" launch '../../etc/passwd' 2>/dev/null; rc=$?
check "registry: launch refuses an id that is not a plain name" '[[ $rc == 1 && ! -s $MOCK/log ]]'

# A future settings app: one registry file is enough.
cat > "$desk/settings-apps/demiarch-sample-tool.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Sample Tool
Comment=Example future settings app
Icon=preferences-other
Exec=bash -c "exec ~/.config/hypr/settings.sh launch sample-tool"
Keywords=sample;future;tool;
Categories=Settings;
X-demiArch-Action=sample-tool.sh --open
EOF
cat > "$desk/hypr/sample-tool.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'sample-tool.sh %s\n' "$*" >> "$MOCK/log"
MOCK
chmod +x "$desk/hypr/sample-tool.sh"
cat > "$desk/settings-apps/demiarch-hidden.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Hidden tool
Hidden=true
X-demiArch-Action=keys
EOF
check "registry: a new entry appears in list without an order, after the ordered ones; Hidden=true entries stay out" \
  '[[ $(bash "$settings" list | cut -f1 | tr "\n" " ") == "keys display-settings wallpaper-manager update-channel sample-tool " ]]'
reset_state
bash "$settings" launch wallpaper-manager
check "registry: launch wallpaper-manager starts wallpaper-manager.sh" 'grep -qx "wallpaper-manager.sh " "$MOCK/log"'
reset_state
bash "$settings" launch sample-tool
check "registry: a new entry's action runs the script next to settings.sh, with its arguments" \
  'grep -qx "sample-tool.sh --open" "$MOCK/log"'

# ──────────────────────────────────────────────────────────────────── Settings Hub ──
reset_state; answers 1
bash "$settings"
check "hub: rofi gets a searchable dmenu (-i, -no-custom, icons, -format i, prompt Settings)" \
  'grep -q -- "-dmenu -i -no-custom -show-icons -format i -p Settings" "$MOCK/rofi-args" && grep -q "Search settings" "$MOCK/rofi-args"'
check "hub: the rows are the registry entries in order, with description, icon and searchable keywords" \
  '[[ $(rows_text) == "$(printf "Keys / Cheatsheet   Every keyboard shortcut of the demiArch desktop|icon|input-keyboard|meta|demiarch,settings,keys,keybindings,shortcuts,cheatsheet,help,\nDisplay settings   Resolution, refresh rate and scale for each monitor|icon|preferences-desktop-display|meta|demiarch,settings,display,monitor,screen,resolution,refresh,scale,\nWallpaper Manager   Toggle wallpapers in rotation and preview them|icon|preferences-desktop-wallpaper|meta|demiarch,settings,wallpaper,background,rotation,theme,video,\nUpdate channel   Follow the stable releases (main) or the staging branch when updating|icon|system-software-update|meta|demiarch,settings,update,channel,staging,debug,release,branch,\nSample Tool   Example future settings app|icon|preferences-other|meta|sample,future,tool,\n")" ]]'
check "hub: choosing row 1 starts Display settings" 'grep -qx "display.sh " "$MOCK/log"'
reset_state; answers 0
bash "$settings"
check "hub: choosing row 0 opens the cheatsheet" 'grep -q "^ghostty .*cheatsheet.txt" "$MOCK/log"'
reset_state; answers 2
bash "$settings"
check "hub: choosing row 2 starts Wallpaper Manager" 'grep -qx "wallpaper-manager.sh " "$MOCK/log"'
reset_state; answers 4
bash "$settings"
check "hub: choosing the new entry starts it" 'grep -qx "sample-tool.sh --open" "$MOCK/log"'
reset_state
bash "$settings"
check "hub: Escape (no choice) starts nothing" '! grep -qv "^pkill " "$MOCK/log"'
reset_state; answers 7
bash "$settings"
check "hub: a row number out of range starts nothing" '! grep -qv "^pkill " "$MOCK/log"'
reset_state; answers ""
bash "$settings"
check "hub: an empty answer (custom text) starts nothing" '! grep -qv "^pkill " "$MOCK/log"'

rm -f "$desk/settings-apps/demiarch-sample-tool.desktop" "$desk/settings-apps/demiarch-hidden.desktop"

# ─────────────────────────────────────────────── Update channel (demiArch #42) ──
# channel.sh, opened from the hub: the rofi menu of channels, and saving through
# "demiarch channel". A fake machine state lives in $work/chan (DEMIARCH_DESTDIR).
channel_ui=$desk/hypr/channel.sh
chan=$work/chan
mkdir -p "$chan/etc/demiarch"
export DEMIARCH_DESTDIR=$chan DEMIARCH_COMMAND=$repo/bin/demiarch
chan_is() { grep -qx "DEMIARCH_CHANNEL=\"$1\"" "$chan/etc/demiarch/state.conf"; }

check "channel ui: launch update-channel starts channel.sh" \
  'reset_state; bash "$settings" launch update-channel; grep -q -- "-p Update channel: main" "$MOCK/rofi-args"'
check "channel ui: with nothing saved the channel is main" '[[ $(bash "$channel_ui" current) == main ]]'
reset_state; answers 1
bash "$channel_ui"
check "channel ui: the menu shows the active channel in the prompt and marks it in the list" \
  'grep -q -- "-dmenu -i -no-custom -format i -p Update channel: main" "$MOCK/rofi-args" && grep -q "main   latest stable release   (current)" "$MOCK/rofi-rows" && grep -q "^staging   staging branch$" "$MOCK/rofi-rows"'
check "channel ui: the menu is the small rofi box, with no fullscreen padding, and starts the backdrop" \
  'grep -q "window { width: 420px; height: 0px; }" "$MOCK/rofi-args" && ! grep -q "padding: calc" "$MOCK/rofi-args" && grep -q "rofi-backdrop.sh" "$channel_ui"'
check "channel ui: choosing staging saves DEMIARCH_CHANNEL=staging" 'chan_is staging && [[ $(bash "$channel_ui" current) == staging ]]'
reset_state; answers 0
bash "$channel_ui"
check "channel ui: choosing main switches back to main" 'chan_is main && [[ $(bash "$channel_ui" current) == main ]]'
reset_state; answers 0
bash "$channel_ui"
check "channel ui: choosing the current channel changes nothing" 'chan_is main'
reset_state
bash "$channel_ui"
check "channel ui: Escape (no choice) changes nothing" 'chan_is main'
reset_state; answers 7
bash "$channel_ui"
check "channel ui: a row out of range changes nothing" 'chan_is main'
bash "$channel_ui" set staging
check "channel ui: set staging from the command line" 'chan_is staging'
bash "$channel_ui" set stable
check "channel ui: set stable saves main" 'chan_is main'
bash "$channel_ui" set 'bad name' 2>/dev/null; rc=$?
check "channel ui: a bad channel name is refused and changes nothing" '[[ $rc != 0 ]] && chan_is main'
unset DEMIARCH_DESTDIR DEMIARCH_COMMAND

# ─────────────────────────────────────────────── main launcher and converge wiring ──
# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/desktop.sh
source "$repo/lib/desktop.sh"
export DEMIARCH_ROOT=$repo

apply_profile() {
  local d=$1
  rm -rf "$work/apply-$d"; mkdir -p "$work/apply-$d"
  HOME=$work/apply-$d DEMIARCH_USER=$USER desktop_apply "$d" > "$work/apply-$d.log" 2>&1
}

for d in standard tiling; do
  apply_profile "$d"
  apps=$work/apply-$d/.local/share/applications
  check "launcher ($d): desktop_apply links every registry entry into ~/.local/share/applications" \
    '[[ -L $apps/demiarch-keys.desktop && -L $apps/demiarch-display-settings.desktop && -L $apps/demiarch-wallpaper-manager.desktop ]] && [[ $(readlink "$apps/demiarch-keys.desktop") == "$shared/settings-apps/demiarch-keys.desktop" ]] && [[ $(readlink "$apps/demiarch-display-settings.desktop") == "$shared/settings-apps/demiarch-display-settings.desktop" ]] && [[ $(readlink "$apps/demiarch-wallpaper-manager.desktop") == "$shared/settings-apps/demiarch-wallpaper-manager.desktop" ]]'
  check "launcher ($d): settings.sh is still linked into ~/.config/hypr, where the entries' Exec looks" \
    '[[ $(readlink "$work/apply-$d/.config/hypr/settings.sh") == "$shared/hypr/settings.sh" ]]'
  HOME=$work/apply-$d DEMIARCH_USER=$USER desktop_apply "$d" > "$work/apply-$d.again" 2>&1
  check "launcher ($d): running it again changes nothing" '! grep -q "^linked .*/applications/" "$work/apply-$d.again"'
done

# Dry run says what it would do and writes nothing.
rm -rf "$work/dry"; mkdir -p "$work/dry"
HOME=$work/dry DEMIARCH_USER=$USER DEMIARCH_DRY_RUN=1 desktop_apply standard > "$work/dry.log" 2>&1
check "launcher: a dry run reports the settings app links and creates none" \
  'grep -q "would link .*/.local/share/applications/demiarch-display-settings.desktop" "$work/dry.log" && [[ ! -e $work/dry/.local/share/applications ]]'

# A link of ours to a settings app that was removed from the registry is cleaned up; other
# files with the same prefix are left alone.
apps=$work/apply-standard/.local/share/applications
ln -s "$shared/settings-apps/demiarch-old-tool.desktop" "$apps/demiarch-old-tool.desktop"
printf '[Desktop Entry]\n' > "$apps/demiarch-mine.desktop"
ln -s /somewhere/else/demiarch-foreign.desktop "$apps/demiarch-foreign.desktop"
HOME=$work/apply-standard DEMIARCH_USER=$USER desktop_apply standard > "$work/clean.log" 2>&1
check "launcher: a stale link to a removed settings app is removed, other demiarch-* files stay" \
  '[[ ! -L $apps/demiarch-old-tool.desktop && -f $apps/demiarch-mine.desktop && -L $apps/demiarch-foreign.desktop && -L $apps/demiarch-keys.desktop ]] && grep -q "removed .*demiarch-old-tool.desktop" "$work/clean.log"'

# A person's own file with the name of an entry is backed up, not lost.
rm -f "$apps/demiarch-keys.desktop"; printf 'mine\n' > "$apps/demiarch-keys.desktop"
HOME=$work/apply-standard DEMIARCH_USER=$USER desktop_apply standard > /dev/null 2>&1
check "launcher: an existing file of the person's own is backed up before the link replaces it" \
  '[[ -L $apps/demiarch-keys.desktop ]] && grep -rq "^mine$" "$work/apply-standard/.local/state/demiarch/backups/"'

check "launcher: the main launcher is rofi drun, which reads ~/.local/share/applications" \
  'grep -q "exec rofi -show drun" "$shared/hypr/launcher.sh" && grep -q "modes: *\"drun\"" "$shared/rofi/config.rasi"'
check "hub: the dA button still opens settings.sh" \
  'grep -q "\"on-click\": \"~/.config/hypr/settings.sh --anchor northwest\"" "$shared/waybar/config.jsonc"'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
