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
cat > "$desk/hypr/network-manager.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'network-manager.sh %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$desk/hypr/sound.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'sound.sh %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$desk/hypr/bluetooth.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'bluetooth.sh %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$desk/hypr/windows.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'windows.sh %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$desk/hypr/notifications.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'notifications.sh %s\n' "$*" >> "$MOCK/log"
MOCK
cat > "$desk/hypr/hyprland-settings.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprland-settings.sh %s\n' "$*" >> "$MOCK/log"
MOCK
chmod +x "$desk/hypr/display.sh" "$desk/hypr/windows.sh" "$desk/hypr/notifications.sh" "$desk/hypr/hyprland-settings.sh" "$desk/hypr/wallpaper-manager.sh" "$desk/hypr/network-manager.sh" \
  "$desk/hypr/sound.sh" "$desk/hypr/bluetooth.sh"

export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_RUNTIME_DIR=$work/run
export PATH=$work/bin:$PATH DEMIARCH_MENU_BIN="$work/bin/rofi"

reset_state() { : > "$MOCK/log"; : > "$MOCK/answers"; : > "$MOCK/rofi-args"; : > "$MOCK/rofi-rows"; }
answers() { printf '%s\n' "$@" > "$MOCK/answers"; }
rows_text() { tr '\0\037' '|' < "$MOCK/rofi-rows"; }

# ─────────────────────────────────────────────────────────────────────── registry ──
check "registry: list shows Keys / Cheatsheet, Displays, Advanced, Windows, Bar, Notifications, Keyboard, Cursor, Wallpaper Manager, Network Manager, Sound, Apps, Bluetooth, Local AI assistant, Startup, Screensaver, and Update in order, with descriptions and icons" \
  '[[ $(bash "$settings" list) == "$(printf "keys\tKeys / Cheatsheet\tEvery keyboard shortcut of the desktop\tinput-keyboard\tsettings;keys;keybindings;shortcuts;cheatsheet;help;\ndisplay-settings\tDisplays\tArrange monitors and configure resolution, refresh rate, scale, rotation, VRR, HDR and profiles\tpreferences-desktop-display\tsettings;displays;display;monitor;screen;resolution;refresh;scale;rotation;mirror;vrr;hdr;profiles;\nhyprland\tAdvanced\tConfigure all Hyprland compositor, decoration, input, layout, and rendering settings\tpreferences-system\tadvanced;hyprland;compositor;decoration;rounding;blur;gaps;borders;animations;input;touchpad;gestures;layout;dwindle;master;scrolling;aspect ratio;render;cursor;\nwindows\tWindows\tTitle bars, focus on hover, and the tiling layout\tpreferences-system-windows\tsettings;windows;title;bars;titlebars;hyprbars;focus;hover;follow;mouse;floating;tiling;layout;dwindle;master;\nbar\tBar\tAuto-hide, bar appearance, hover previews, and taskbar drag and drop\tpreferences-desktop\tsettings;bar;taskbar;auto-hide;autohide;hover;previews;drag;drop;follow;workspace;borders;height;\nnotifications\tNotifications\tChoose the screen corner where notification popups appear\tpreferences-system-notifications\tsettings;notifications;popups;position;corner;swaync;\nkeyboard\tKeyboard\tSwap Caps Lock and the Super (Windows) keys\tinput-keyboard\tsettings;keyboard;numlock;num lock;caps;capslock;super;windows;swap;keys;ergonomics;\ncursor\tCursor\tTurn the morphing cursor on or off, change its size, and choose or import cursor themes\tpreferences-desktop-theme\tsettings;cursor;pointer;mouse;theme;size;morph;import;\nwallpaper-manager\tWallpaper Manager\tToggle wallpapers in rotation and preview them\tpreferences-desktop-wallpaper\tsettings;wallpaper;background;rotation;theme;video;\nnetwork-manager\tNetwork Manager\tManage Wi-Fi, wired connections, VPNs and saved profiles\tnetwork-workgroup\tsettings;network;wifi;ethernet;vpn;internet;connections;\nsound\tSound\tChange the volume, mute, and default speakers, headphones and microphone\tmultimedia-volume-control\tsettings;sound;audio;volume;mute;speakers;headphones;microphone;pulse;pipewire;\napps\tApps\tInstall optional apps and choose which ones are managed\tsystem-software-install\tsettings;apps;install;manage;applications;optional;\nbluetooth\tBluetooth\tTurn Bluetooth on or off, and pair, connect or forget devices\tbluetooth\tsettings;bluetooth;pair;devices;wireless;\nassistant\tLocal AI assistant\tOpen the local assistant chat\tsystem-help\tsettings;assistant;ai;help;chat;\nstartup\tStartup\tChoose what launches at Hyprland startup and which workspace each item opens on\tsystem-run\tsettings;startup;autostart;login;workspace;apps;\nscreensaver\tScreensaver\tTurn the screensaver on or off, its idle time, effects, ASCII art and preview\tpreferences-desktop-screensaver\tsettings;screensaver;idle;effects;ascii;art;preview;lock;screen;\nupdate\tUpdate\tUpdate the system, desktop, and vetted AUR packages\tsystem-software-update\tsettings;update;updater;upgrade;packages;system;
ly-settings	Login Screen	Change the ly login screen background, colors, clocks and layout	system-lock-screen	settings;login;ly;display manager;greeter;background;gradient;purple;")" ]]'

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

# #252: typing "demiarch" in the app launcher must not match every settings app, so the
# entries say GenericName=Settings and carry no "demiarch" in Keywords= or Comment=.
registry_unbranded() {
  local f
  for f in "$shared"/settings-apps/*.desktop; do
    grep -qx 'GenericName=Settings' "$f" || return 1
    grep -i '^Keywords=' "$f" | grep -qi 'demiarch' && return 1
    grep -i '^Comment' "$f" | grep -qi 'demiarch' && return 1
  done
  return 0
}
check "registry: every entry has GenericName=Settings, and neither Keywords= nor Comment= mentions demiarch (#252)" \
  registry_unbranded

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
  '[[ $(bash "$settings" list | cut -f1 | tr "\n" " ") == "keys display-settings hyprland windows bar notifications keyboard cursor wallpaper-manager network-manager sound apps bluetooth assistant startup screensaver update ly-settings sample-tool " ]]'
reset_state
bash "$settings" launch wallpaper-manager
check "registry: launch wallpaper-manager starts wallpaper-manager.sh" 'grep -qx "wallpaper-manager.sh " "$MOCK/log"'
reset_state
bash "$settings" launch network-manager
check "registry: launch network-manager starts network-manager.sh" 'grep -qx "network-manager.sh " "$MOCK/log"'
reset_state
bash "$settings" launch sound
check "registry: launch sound starts sound.sh without a corner anchor" 'grep -qx "sound.sh " "$MOCK/log"'
reset_state
bash "$settings" launch bluetooth
check "registry: launch bluetooth starts bluetooth.sh without a corner anchor" 'grep -qx "bluetooth.sh " "$MOCK/log"'
reset_state
bash "$settings" launch sample-tool
check "registry: a new entry's action runs the script next to settings.sh, with its arguments" \
  'grep -qx "sample-tool.sh --open" "$MOCK/log"'

# ──────────────────────────────────────────────────────────────────── Settings Hub ──
reset_state; answers display-settings
bash "$settings"
check "hub: native menu gets a searchable menu (--menu-id settings, --title Settings, --search)" \
  'grep -q -- "--menu-id settings --title Settings --anchor center --width 420 --search" "$MOCK/rofi-args" && grep -q "Search settings" "$MOCK/rofi-args"'
check "hub: the rows are the registry entries in order, with id, name, description, icon and searchable keywords" \
  '[[ $(wc -l < "$MOCK/rofi-rows") == 19 ]] && grep -q $'"'"'^keys\tKeys / Cheatsheet\t'"'"' "$MOCK/rofi-rows" && grep -q $'"'"'^sample-tool\tSample Tool\tExample future settings app\tpreferences-other\tsample future tool '"'"' "$MOCK/rofi-rows"'
check "hub: choosing display-settings starts Displays" 'grep -qx "display.sh " "$MOCK/log"'
reset_state; answers keys
bash "$settings"
check "hub: choosing keys opens the cheatsheet" 'grep -q "^ghostty .*cheatsheet.txt" "$MOCK/log"'
reset_state; answers windows
bash "$settings"
check "hub: choosing windows starts Windows" 'grep -qx "windows.sh " "$MOCK/log"'
reset_state; answers notifications
bash "$settings"
check "hub: choosing notifications starts Notifications" 'grep -qx "notifications.sh " "$MOCK/log"'
reset_state; answers wallpaper-manager
bash "$settings"
check "hub: choosing wallpaper-manager starts Wallpaper Manager" 'grep -qx "wallpaper-manager.sh " "$MOCK/log"'
reset_state; answers network-manager
bash "$settings"
check "hub: choosing network-manager starts Network Manager" 'grep -qx "network-manager.sh " "$MOCK/log"'
reset_state; answers sound
bash "$settings"
check "hub: choosing sound starts Sound" 'grep -qx "sound.sh " "$MOCK/log"'
reset_state; answers bluetooth
bash "$settings"
check "hub: choosing bluetooth starts Bluetooth" 'grep -qx "bluetooth.sh " "$MOCK/log"'
reset_state; answers sample-tool
bash "$settings"
check "hub: choosing the new entry starts it" 'grep -qx "sample-tool.sh --open" "$MOCK/log"'
reset_state
bash "$settings"
check "hub: Escape (no choice) starts nothing" '! grep -qv "^pkill " "$MOCK/log"'
reset_state; answers ""
bash "$settings"
check "hub: an empty answer starts nothing" '! grep -qv "^pkill " "$MOCK/log"'
rm -f "$desk/settings-apps/demiarch-sample-tool.desktop" "$desk/settings-apps/demiarch-hidden.desktop"

# ─────────────────────────────────────────────── Update channel (demiArch #42) ──
# channel.sh, opened from the bar updates menu: the rofi menu of channels, and saving through
# "demiarch channel". A fake machine state lives in $work/chan (DEMIARCH_DESTDIR).
channel_ui=$desk/hypr/channel.sh
chan=$work/chan
mkdir -p "$chan/etc/demiarch"
export DEMIARCH_DESTDIR=$chan DEMIARCH_COMMAND=$repo/bin/demiarch
chan_is() { grep -qx "DEMIARCH_CHANNEL=\"$1\"" "$chan/etc/demiarch/state.conf"; }

check "channel ui: the Settings Hub no longer lists a separate Update channel entry (#401)" \
  '! [[ -e $desk/settings-apps/demiarch-update-channel.desktop ]] && ! bash "$settings" list | cut -f1 | grep -qx update-channel'
check "channel ui: channel.sh settings still opens the GTK3 settings window (not a corner popup)" \
  'reset_state; out=$(bash "$channel_ui" settings --dump); grep -q "\"current\": \"main\"" <<< "$out"'
check "channel ui: with nothing saved the channel is main" '[[ $(bash "$channel_ui" current) == main ]]'
reset_state; answers staging
bash "$channel_ui" menu
check "channel ui: the menu shows the active channel in the subtitle and marks it with current badge" \
  'grep -q -- "--menu-id channel --title Update channel --subtitle main" "$MOCK/rofi-args" && grep -q $'"'"'^main\tmain\tlatest stable release\t.*\tcurrent$'"'"' "$MOCK/rofi-rows" && grep -q $'"'"'^staging\tstaging\tstaging branch\t'"'"' "$MOCK/rofi-rows"'
check "channel ui: choosing staging saves DEMIARCH_CHANNEL=staging" 'chan_is staging && [[ $(bash "$channel_ui" current) == staging ]]'
reset_state; answers main
bash "$channel_ui" menu
check "channel ui: choosing main switches back to main" 'chan_is main && [[ $(bash "$channel_ui" current) == main ]]'
reset_state; answers main
bash "$channel_ui" menu
check "channel ui: choosing the current channel changes nothing" 'chan_is main'
reset_state
bash "$channel_ui" menu
check "channel ui: Escape (no choice) changes nothing" 'chan_is main'
bash "$channel_ui" set staging
check "channel ui: set staging from the command line" 'chan_is staging'
bash "$channel_ui" set stable
check "channel ui: set stable saves main" 'chan_is main'
bash "$channel_ui" set 'bad name' 2>/dev/null; rc=$?
check "channel ui: a bad channel name is refused and changes nothing" '[[ $rc != 0 ]] && chan_is main'
unset DEMIARCH_DESTDIR DEMIARCH_COMMAND

# ─────────────────────────────── Update channel on an installed system (demiArch #57) ──
# Installed, core/ is /usr/local/lib/demiarch, so the script is at
# /usr/local/lib/demiarch/desktops/shared/hypr/channel.sh and demiarch is
# /usr/local/bin/demiarch (a link to the toolbox). Before the fix channel.sh looked for
# /usr/local/lib/bin/demiarch, and "current" quietly said main.
inst=$work/installed
ilib=$inst/usr/local/lib/demiarch
mkdir -p "$ilib/desktops/shared" "$ilib/bin" "$inst/usr/local/bin" "$inst/state/etc/demiarch" "$inst/pathbin" "$inst/links"
cp -r "$shared/hypr" "$ilib/desktops/shared/"
cp "$repo/bin/demiarch" "$ilib/bin/demiarch"
cp -r "$repo/lib" "$repo/tools" "$ilib/"
ln -s ../lib/demiarch/bin/demiarch "$inst/usr/local/bin/demiarch"
ichan=$ilib/desktops/shared/hypr/channel.sh
ln -s "$ichan" "$inst/links/channel.sh"
printf 'DEMIARCH_CHANNEL="staging"\n' > "$inst/state/etc/demiarch/state.conf"
istate_is() { grep -qx "DEMIARCH_CHANNEL=\"$1\"" "$inst/state/etc/demiarch/state.conf"; }
# A PATH without any demiarch, keeping the system tools the scripts use.
bare_path=$work/bin:/usr/bin:/bin
run_installed() { env -u DEMIARCH_COMMAND DEMIARCH_STATE_FILE="$inst/state/etc/demiarch/state.conf" PATH="$1" bash "$2" "${@:3}" 2>"$inst/err"; }

check "installed channel: precondition, the old repo-root guess /usr/local/lib has no bin/demiarch, and the test PATH has no demiarch" \
  '[[ ! -e $inst/usr/local/lib/bin/demiarch ]] && ! PATH=$bare_path command -v demiarch >/dev/null'
check "installed channel: current reads staging from the toolbox's bin/demiarch, not main" \
  '[[ $(run_installed "$bare_path" "$ichan" current) == staging ]]'
check "installed channel: current through a symlink to the installed script reads staging" \
  '[[ $(run_installed "$bare_path" "$inst/links/channel.sh" current) == staging ]]'
check "installed channel: set main from the command line saves main" \
  'run_installed "$bare_path" "$ichan" set main >/dev/null; istate_is main'
check "installed channel: set staging from the command line saves staging" \
  'run_installed "$bare_path" "$ichan" set staging >/dev/null; istate_is staging'
check "installed channel: the menu marks staging as current" \
  'reset_state; answers ""; run_installed "$bare_path" "$ichan" menu >/dev/null; grep -q -- "--menu-id channel --title Update channel --subtitle staging" "$MOCK/rofi-args" && grep -q $'"'"'^staging\tstaging\tstaging branch\t.*\tcurrent$'"'"' "$MOCK/rofi-rows"'

# The toolbox binary missing: fall back to demiarch on PATH, then to /usr/local/bin/demiarch.
mv "$ilib/bin/demiarch" "$ilib/bin/demiarch.off"
ln -s "$ilib/bin/demiarch.off" "$inst/pathbin/demiarch"
check "installed channel: no toolbox binary, demiarch found on PATH, current reads staging" \
  '[[ $(run_installed "$inst/pathbin:$bare_path" "$ichan" current) == staging ]]'
check "installed channel: no toolbox binary, demiarch found on PATH, set main saves main" \
  'run_installed "$inst/pathbin:$bare_path" "$ichan" set main >/dev/null; istate_is main'
run_installed "$inst/pathbin:$bare_path" "$ichan" set staging >/dev/null
mkdir -p "$inst/fake-usr-local-bin"
ln -s "$ilib/bin/demiarch.off" "$inst/fake-usr-local-bin/demiarch"
sed "s#/usr/local/bin/demiarch#$inst/fake-usr-local-bin/demiarch#g" "$ichan" > "$ilib/desktops/shared/hypr/channel-fallback.sh"
check "installed channel: no toolbox binary and none on PATH, /usr/local/bin/demiarch fallback reads staging" \
  '[[ $(run_installed "$bare_path" "$ilib/desktops/shared/hypr/channel-fallback.sh" current) == staging ]]'
printf '#!/usr/bin/env bash\nprintf "Update channel: override (test)\n"\n' > "$inst/override"; chmod +x "$inst/override"
check "installed channel: DEMIARCH_COMMAND wins over the toolbox binary" \
  'mv "$ilib/bin/demiarch.off" "$ilib/bin/demiarch"; [[ $(DEMIARCH_COMMAND=$inst/override DEMIARCH_STATE_FILE="$inst/state/etc/demiarch/state.conf" PATH=$bare_path bash "$ichan" current) == override ]]'
check "checkout channel: without DEMIARCH_COMMAND, current reads the saved channel through core/bin/demiarch" \
  '[[ $(env -u DEMIARCH_COMMAND DEMIARCH_STATE_FILE="$inst/state/etc/demiarch/state.conf" PATH=$bare_path bash "$repo/desktops/shared/hypr/channel.sh" current) == staging ]]'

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

for d in floating tiling; do
  apply_profile "$d"
  apps=$work/apply-$d/.local/share/applications
  check "launcher ($d): desktop_apply links every registry entry into ~/.local/share/applications" \
    '[[ -L $apps/demiarch-keys.desktop && -L $apps/demiarch-display-settings.desktop && -L $apps/demiarch-wallpaper-manager.desktop && -L $apps/demiarch-network-manager.desktop && -L $apps/demiarch-sound.desktop && -L $apps/demiarch-bluetooth.desktop ]] && [[ $(readlink "$apps/demiarch-keys.desktop") == "$shared/settings-apps/demiarch-keys.desktop" ]] && [[ $(readlink "$apps/demiarch-display-settings.desktop") == "$shared/settings-apps/demiarch-display-settings.desktop" ]] && [[ $(readlink "$apps/demiarch-wallpaper-manager.desktop") == "$shared/settings-apps/demiarch-wallpaper-manager.desktop" ]] && [[ $(readlink "$apps/demiarch-network-manager.desktop") == "$shared/settings-apps/demiarch-network-manager.desktop" ]] && [[ $(readlink "$apps/demiarch-sound.desktop") == "$shared/settings-apps/demiarch-sound.desktop" ]] && [[ $(readlink "$apps/demiarch-bluetooth.desktop") == "$shared/settings-apps/demiarch-bluetooth.desktop" ]]'
  check "launcher ($d): settings.sh is still linked into ~/.config/hypr, where the entries' Exec looks" \
    '[[ $(readlink "$work/apply-$d/.config/hypr/settings.sh") == "$shared/hypr/settings.sh" ]]'
  HOME=$work/apply-$d DEMIARCH_USER=$USER desktop_apply "$d" > "$work/apply-$d.again" 2>&1
  check "launcher ($d): running it again changes nothing" '! grep -q "^linked .*/applications/" "$work/apply-$d.again"'
done

# Dry run says what it would do and writes nothing.
rm -rf "$work/dry"; mkdir -p "$work/dry"
HOME=$work/dry DEMIARCH_USER=$USER DEMIARCH_DRY_RUN=1 desktop_apply floating > "$work/dry.log" 2>&1
check "launcher: a dry run reports the settings app links and creates none" \
  'grep -q "would link .*/.local/share/applications/demiarch-display-settings.desktop" "$work/dry.log" && [[ ! -e $work/dry/.local/share/applications ]]'

# A link of ours to a settings app that was removed from the registry is cleaned up; other
# files with the same prefix are left alone.
apps=$work/apply-floating/.local/share/applications
ln -s "$shared/settings-apps/demiarch-old-tool.desktop" "$apps/demiarch-old-tool.desktop"
printf '[Desktop Entry]\n' > "$apps/demiarch-mine.desktop"
ln -s /somewhere/else/demiarch-foreign.desktop "$apps/demiarch-foreign.desktop"
HOME=$work/apply-floating DEMIARCH_USER=$USER desktop_apply floating > "$work/clean.log" 2>&1
check "launcher: a stale link to a removed settings app is removed, other demiarch-* files stay" \
  '[[ ! -L $apps/demiarch-old-tool.desktop && -f $apps/demiarch-mine.desktop && -L $apps/demiarch-foreign.desktop && -L $apps/demiarch-keys.desktop ]] && grep -q "removed .*demiarch-old-tool.desktop" "$work/clean.log"'

# A person's own file with the name of an entry is backed up, not lost.
rm -f "$apps/demiarch-keys.desktop"; printf 'mine\n' > "$apps/demiarch-keys.desktop"
HOME=$work/apply-floating DEMIARCH_USER=$USER desktop_apply floating > /dev/null 2>&1
check "launcher: an existing file of the person's own is backed up before the link replaces it" \
  '[[ -L $apps/demiarch-keys.desktop ]] && grep -rq "^mine$" "$work/apply-floating/.local/state/demiarch/backups/"'

check "launcher: the main launcher is the native GTK3 app-launcher.py, which reads ~/.local/share/applications" \
  'grep -q "app-launcher.py" "$shared/hypr/launcher.sh" && grep -q "xdg_application_dirs" "$shared/hypr/app-launcher.py"'
check "hub: the dA button still opens settings.sh" \
  'grep -qF "[os.path.join(config_home(), \"hypr\", \"settings.sh\"), \"--anchor\", \"northwest\"]" "$shared/hypr/demiarch-bar.py"'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
