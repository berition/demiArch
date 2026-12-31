# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Desktop profiles. Source from packages.sh (which install.sh and demiarch install both load):
#   source "$DEMIARCH_ROOT/lib/desktop.sh"
#
# A desktop profile is a folder in core/desktops/<name>/ with a profile.conf. Its links put
# small Hyprland Lua layers (most of them in core/desktops/shared/), a Waybar and a swaync
# config into ~/.config. The hardware layer (~/.config/hypr/hardware.lua) is generated here
# from detected hardware and is not part of the repo.
#
#   floating  Windows-style: floating windows, Alt+Tab, a taskbar along the bottom (default)
#   tiling    Keyboard-driven tiling Hyprland, with a top bar Super+Shift+B hides
#   none      no desktop at all (handled by the installer; there is no folder)
#
# "native", the name of the old tiling profile, still works and means tiling.
# ──────────────────────────────────────────────────────────────────────────────────────────────

# shellcheck source=core/lib/hardware.sh
source "$DEMIARCH_ROOT/lib/hardware.sh"

# hardware_ensure: fill HW_* for the machine we are standing on. Safe to call again.
hardware_ensure() {
  hardware_detect
  hardware_choose_gpu_packages
}

# config_user: the account whose home receives config. DEMIARCH_USER wins, then the
# account running this, then the account that used sudo.
config_user() {
  if [[ -n ${DEMIARCH_USER:-} ]]; then printf '%s' "$DEMIARCH_USER"; return 0; fi
  if [[ $EUID -ne 0 ]]; then printf '%s' "${USER:-}"; return 0; fi
  if [[ -n ${SUDO_USER:-} && $SUDO_USER != root ]]; then printf '%s' "$SUDO_USER"; return 0; fi
  die "set DEMIARCH_USER to the account that should receive the desktop config"
}

# config_home: that account's home directory.
config_home() {
  local user=${1:-} home
  if [[ -z $user ]]; then user=$(config_user); fi
  if [[ $user == "${USER:-}" && $EUID -ne 0 && -n ${HOME:-} ]]; then printf '%s' "$HOME"; return 0; fi
  home=$(getent passwd "$user" | cut -d: -f6)
  [[ -n $home ]] || die "there is no account named $user"
  printf '%s' "$home"
}

# ensure_user_dir DIR: create DIR, and when this runs as root hand the new directories
# under the account's home back to that account.
ensure_user_dir() {
  local dir=$1 user home group current
  user_home_guard "$dir"
  if home=$(user_home_root_for) && [[ $dir == "${home%/}"/* ]]; then
    # Made as the account, after existing folders on the way are handed to it, so a folder
    # an earlier root run left behind does not stop it.
    home=${home%/}
    user=$(config_user)
    group=$(id -gn "$user")
    current=$dir
    while [[ $current == "$home"/* ]]; do
      if [[ -d $current ]]; then chown -h "$user:$group" "$current"; fi
      current=$(dirname "$current")
    done
    user_home_as_account "$dir" install -d "$dir"
  else
    install -d "$dir"
  fi
  [[ $EUID -eq 0 ]] || return 0
  user=$(config_user)
  home=$(config_home "$user")
  home=${home%/}
  [[ $dir == "$home"/* ]] || return 0
  group=$(id -gn "$user")
  current=$dir
  while [[ $current == "$home"/* ]]; do
    chown -h "$user:$group" "$current"
    current=$(dirname "$current")
  done
}

# ─────────────────────────────────────────────────────────────── symlink-safe home writes ──
# Root-run converge, rebuild and update write into the account's home. A symlink planted
# there (say ~/.config -> /etc) would make root write, truncate or chown whatever it points
# at. So when this runs as root for another account (#382):
#   - every component below the home, down to the path itself, must not be a symlink;
#   - directories are made, and files written, copied, linked, moved and removed, as the
#     account through runuser, so a symlink swapped in after the check only reaches what the
#     account could reach itself;
#   - ownership is handed over with chown -h, which never follows a symlink.
# Run as the account itself, nothing changes: its own symlinks (a ~/.config kept in a
# dotfiles repository, say) keep working.

# user_home_root_for: the account's home when this runs as root for another account,
# otherwise nothing (and a non-zero status).
user_home_root_for() {
  local user
  [[ $EUID -eq 0 ]] || return 1
  user=$(config_user 2>/dev/null) || return 1
  [[ -n $user && $user != root ]] || return 1
  config_home "$user" 2>/dev/null
}

# user_home_guard PATH [parents]: refuse PATH when it, or a folder between the account's home
# and it, is a symlink. "parents" checks only the folders above PATH, for operations that act
# on a symlink itself (removing it, moving it, replacing it with a link).
user_home_guard() {
  local path=$1 scope=${2:-all} home rel current part
  local -a parts=()
  home=$(user_home_root_for) || return 0
  home=${home%/}
  [[ -n $home && $path == "$home"/* ]] || return 0
  rel=${path#"$home"/}
  if [[ $scope == parents ]]; then
    if [[ $rel == */* ]]; then rel=${rel%/*}; else rel=''; fi
  fi
  IFS=/ read -r -a parts <<< "$rel"
  current=$home
  for part in "${parts[@]}"; do
    [[ -n $part && $part != . ]] || continue
    [[ $part != .. ]] || die "refusing $path: it has a .. component under $home"
    current=$current/$part
    if [[ -L $current ]]; then
      die "refusing to follow the symlink $current in $home (as root, demiArch does not write through symlinks in the home)"
    fi
  done
  return 0
}

# user_home_as_account PATH COMMAND...: COMMAND as the account when this runs as root for
# another account and PATH is in that account's home, otherwise COMMAND directly.
user_home_as_account() {
  local path=$1 user home runner
  shift
  if home=$(user_home_root_for) && [[ $path == "${home%/}"/* ]]; then
    user=$(config_user)
    runner=$(command -v runuser 2>/dev/null || true)
    [[ -n $runner || ! -x /usr/sbin/runuser ]] || runner=/usr/sbin/runuser
    [[ -n $runner && -x $runner ]] || die "runuser is missing, so root will not write into $home"
    "$runner" -u "$user" -- env HOME="$home" USER="$user" LOGNAME="$user" "$@"
  else
    "$@"
  fi
}

# user_home_write PATH: standard input becomes PATH (truncated), written as the account.
user_home_write() {
  user_home_guard "$1"
  user_home_as_account "$1" bash -c 'cat > "$1"' bash "$1"
}

# user_home_append PATH: standard input is appended to PATH, as the account.
user_home_append() {
  user_home_guard "$1"
  user_home_as_account "$1" bash -c 'cat >> "$1"' bash "$1"
}

# user_home_chmod MODE PATH: chmod PATH as the account.
user_home_chmod() {
  user_home_guard "$2"
  user_home_as_account "$2" chmod "$1" "$2"
}

# conf_get FILE KEY: the value of one KEY="value" line. Empty when the key is absent.
# Read as text, not sourced, so a module file cannot change the installer's variables.
conf_get() {
  local file=$1 key=$2 line value
  [[ -f $file ]] || return 1
  # -m 1 stops after one match. A pipe to head would be a SIGPIPE under pipefail, and the
  # value would come back empty.
  line=$(grep -m 1 -E "^${key}=" "$file" || true)
  value=${line#*=}
  if [[ $value == \"*\" ]]; then value=${value#\"}; value=${value%\"}; fi
  printf '%s' "$value"
}

# ───────────────────────────────────────────────────────────────────────────── managed files ──
# Files demiArch owns: the account's ~/.config links and the system files it writes. Each
# helper changes a file only when it differs from what the repo says, and moves a differing
# file into a backup folder first, so a person's own edit is never lost:
#   the account's files  ~/.local/state/demiarch/backups/<time>/<path under home>
#   system files         /var/lib/demiarch/backups/<time>/<path>
# They count what they found, for demiarch converge's summary. DEMIARCH_DESTDIR (see
# state.sh) puts system paths under another directory for the tests.
: "${DEMIARCH_DESTDIR:=}"
MANAGED_SAME=0 MANAGED_CHANGED=0 MANAGED_BACKED_UP=0

# managed_same A B: the two files have the same content. sha256sum is in coreutils; cmp is
# not on a base Arch install.
managed_same() {
  [[ -f $1 && -f $2 ]] || return 1
  [[ $(sha256sum < "$1") == "$(sha256sum < "$2")" ]]
}

managed_stamp() {
  [[ -n ${DEMIARCH_BACKUP_STAMP:-} ]] || DEMIARCH_BACKUP_STAMP=$(date +%Y%m%d-%H%M%S)
  export DEMIARCH_BACKUP_STAMP
  printf '%s' "$DEMIARCH_BACKUP_STAMP"
}

# managed_backup_path FILE: where FILE goes when it is backed up.
managed_backup_path() {
  local file=$1 home stamp
  stamp=$(managed_stamp)
  home=$(config_home 2>/dev/null || true)
  if [[ -n $home && $file == "$home"/* ]]; then
    printf '%s' "$home/.local/state/demiarch/backups/$stamp/${file#"$home"/}"
  else
    file=${file#"$DEMIARCH_DESTDIR"}
    printf '%s' "$DEMIARCH_DESTDIR/var/lib/demiarch/backups/$stamp/${file#/}"
  fi
}

# managed_backup FILE: move FILE (a file, a link or a folder) into the backup folder.
managed_backup() {
  local file=$1 dest user group
  managed_stamp >/dev/null   # one backup folder per run, even across many files
  dest=$(managed_backup_path "$file")
  if [[ $dest == */.local/state/demiarch/backups/* ]]; then
    ensure_user_dir "$(dirname "$dest")"
    user_home_guard "$file" parents
    if [[ ${DEMIARCH_KEPT_HOME:-} == 1 ]]; then
      local original=$dest suffix=1
      while [[ -e $dest || -L $dest ]]; do
        dest="$original.$suffix"
        suffix=$((suffix + 1))
      done
    fi
    user_home_as_account "$file" mv -f "$file" "$dest"
    if [[ $EUID -eq 0 ]]; then
      user=$(config_user); group=$(id -gn "$user")
      chown -hR "$user:$group" "$dest"
    fi
  else
    as_root install -d -m 700 "${dest%%/backups/*}/backups"
    as_root install -d "$(dirname "$dest")"
    as_root mv -f "$file" "$dest"
  fi
  MANAGED_BACKED_UP=$(( MANAGED_BACKED_UP + 1 ))
  printf '  saved the old %s in %s\n' "$file" "$dest"
}

# managed_link SOURCE DEST: DEST becomes a symlink to SOURCE.
managed_link() {
  local source=$1 dest=$2 user group
  if [[ -L $dest && $(readlink "$dest") == "$source" ]]; then
    MANAGED_SAME=$(( MANAGED_SAME + 1 ))
    return 0
  fi
  MANAGED_CHANGED=$(( MANAGED_CHANGED + 1 ))
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    if [[ -e $dest || -L $dest ]]; then
      printf 'would link %s -> %s (the file there now is backed up first)\n' "$dest" "$source"
    else
      printf 'would link %s -> %s\n' "$dest" "$source"
    fi
    return 0
  fi
  ensure_user_dir "$(dirname "$dest")"
  user_home_guard "$dest" parents
  if [[ -L $dest && $(readlink "$dest") == "$DEMIARCH_ROOT"/* ]]; then
    if [[ ${DEMIARCH_KEPT_HOME:-} == 1 ]]; then
      managed_backup "$dest" || die "could not back up $dest"
    else
      user_home_as_account "$dest" rm -f "$dest"   # one of ours, for another profile: nothing of the person's to keep
    fi
  elif [[ -L $dest || -d $dest ]]; then
    managed_backup "$dest"
  elif [[ -e $dest ]]; then
    if [[ ${DEMIARCH_KEPT_HOME:-} != 1 ]] && managed_same "$dest" "$source"; then user_home_as_account "$dest" rm -f "$dest"; else managed_backup "$dest"; fi
  fi
  user_home_as_account "$dest" ln -sfn "$source" "$dest"
  if [[ $EUID -eq 0 ]]; then
    user=$(config_user); group=$(id -gn "$user")
    chown -h "$user:$group" "$dest"
  fi
  printf 'linked %s -> %s\n' "$dest" "$source"
}

# managed_file SOURCE DEST MODE: DEST becomes a copy of SOURCE (a system file, as root).
managed_file() {
  local source=$1 dest=$2 mode=${3:-644}
  if [[ ! -L $dest ]] && managed_same "$source" "$dest"; then
    MANAGED_SAME=$(( MANAGED_SAME + 1 ))
    return 0
  fi
  MANAGED_CHANGED=$(( MANAGED_CHANGED + 1 ))
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    if [[ -e $dest || -L $dest ]]; then
      printf 'would update %s (the file there now is backed up first)\n' "$dest"
    else
      printf 'would write %s\n' "$dest"
    fi
    return 0
  fi
  as_root install -d "$(dirname "$dest")"
  if [[ -e $dest || -L $dest ]]; then managed_backup "$dest"; fi
  as_root install -m "$mode" "$source" "$dest"
  printf 'wrote %s\n' "$dest"
}

# managed_text DEST MODE: like managed_file, with the content on standard input.
managed_text() {
  local tmp rc=0
  tmp=$(mktemp "${TMPDIR:-/tmp}/demiarch-managed.XXXXXX")
  cat > "$tmp"
  managed_file "$tmp" "$1" "${2:-644}" || rc=$?
  rm -f "$tmp"
  return "$rc"
}

# desktop_profile_name NAME: the current name of a profile. native was the tiling desktop.
# hyprland, the installer's name for the desktop, means floating. "standard", the old name of
# the floating mode, still works and means floating.
desktop_profile_name() {
  case $1 in
    native) printf 'tiling' ;;
    hyprland|standard) printf 'floating' ;;
    *)      printf '%s' "$1" ;;
  esac
}

# desktop_profile_get NAME KEY: one value from a profile.conf.
desktop_profile_get() {
  local name
  name=$(desktop_profile_name "$1")
  local file=$DEMIARCH_ROOT/desktops/$name/profile.conf
  [[ $name =~ ^[a-z][a-z0-9-]*$ && $name != shared && -f $file ]] || return 1
  conf_get "$file" "$2"
}

desktop_profile_modules() { desktop_profile_get "$1" modules; }

# The default apps a person may turn off. Everything else in a profile is part of the desktop.
# DEMIARCH_SKIP_APPS (words or commas, from the installer's apps page or the environment, and
# kept in /etc/demiarch/state.conf so demiarch update does not bring them back) names the ones
# to leave out. On an installed machine, none left out means all of them.
DEMIARCH_OPTIONAL_APPS="brave-origin grok-bot nautilus btop nvim spotify vesktop steam"

# A new install leaves these out unless they are chosen (#183): Brave Origin, Files, btop and
# Neovim start on; Grok Bot, Spotify, Vesktop and Steam start off, so nothing that needs a
# login is installed by default. The installer uses this only when DEMIARCH_SKIP_APPS is not
# set. On an installed machine a missing DEMIARCH_SKIP_APPS in state.conf still means every
# app, so installs from before this keep what they have.
# shellcheck disable=SC2034  # used by install.sh and wizard.sh
DEMIARCH_DEFAULT_OFF_APPS="grok-bot spotify vesktop steam"

# desktop_local_skip_apps: SKIP_APPS from /etc/demiarch/local.conf, the apps the Apps manager
# (#407) turned off or released from demiArch management after the install. Prints the value
# and succeeds when local.conf has the key (an empty value means no app is turned off);
# fails when there is no such key, so the installer's DEMIARCH_SKIP_APPS in state.conf counts.
# Read as plain KEY=VALUE text, never sourced.
desktop_local_skip_apps() {
  local file line raw found=1
  file=${DEMIARCH_LOCAL_CONF:-$DEMIARCH_DESTDIR/etc/demiarch/local.conf}
  [[ -f $file && -r $file ]] || return 1
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    line=${line#"${line%%[![:space:]]*}"}
    [[ $line == export[[:space:]]* ]] && { line=${line#export}; line=${line#"${line%%[![:space:]]*}"}; }
    [[ $line == SKIP_APPS=* ]] || continue
    raw=${line#SKIP_APPS=}
    raw=${raw#"${raw%%[![:space:]]*}"}
    if [[ $raw == \"* ]]; then raw=${raw#\"}; raw=${raw%%\"*}
    elif [[ $raw == \'* ]]; then raw=${raw#\'}; raw=${raw%%\'*}
    else raw=${raw%%#*}; raw=${raw%"${raw##*[![:space:]]}"}
    fi
    found=0
  done < "$file"
  (( found == 0 )) || return 1
  printf '%s' "$raw"
}

# desktop_skipped_apps: the optional apps turned off, one word each (unknown names ignored).
desktop_skipped_apps() {
  local raw app out=()
  if [[ -v DEMIARCH_SKIP_APPS ]]; then raw=$DEMIARCH_SKIP_APPS
  elif raw=$(desktop_local_skip_apps); then :
  else raw=$(state_get DEMIARCH_SKIP_APPS 2>/dev/null || true); fi
  raw=${raw//,/ }
  # The file manager used to be Thunar; an old choice to leave it out still counts.
  raw=${raw//thunar/nautilus}
  for app in $raw; do
    # Ghostty can be left out by the installer's terminal choice (#596).
    [[ " $DEMIARCH_OPTIONAL_APPS ghostty " == *" $app "* && " ${out[*]:-} " != *" $app "* ]] && out+=("$app")
  done
  echo "${out[*]:-}"
}

# desktop_wanted_modules NAME: the profile's modules, without the apps that are turned off.
desktop_wanted_modules() {
  local module skipped extra
  skipped=" $(desktop_skipped_apps) "
  for module in $(desktop_profile_modules "$1"); do
    [[ $skipped == *" $module "* ]] && continue
    echo "$module"
  done
  # Extra apps chosen in the installer (#596), after the profile's own modules.
  [[ $(desktop_profile_name "$1") != none ]] || return 0
  for extra in $(desktop_extra_apps); do
    echo "$extra"
  done
  # Optional local AI assistant (#610), only after a positive opt-in.
  if declare -F assistant_wanted >/dev/null && [[ $(assistant_wanted) == yes ]]; then
    echo local-assistant
  fi
}
desktop_profile_links() { desktop_profile_get "$1" links; }

# desktop_profile_ready NAME: fail, and say why, when the profile or one of its files is missing.
desktop_profile_ready() {
  local name=$1 module pair
  desktop_profile_get "$name" title >/dev/null || { echo "there is no desktop profile called $name"; return 1; }
  for module in $(desktop_profile_modules "$name"); do
    [[ -f $DEMIARCH_ROOT/packages/$module.conf ]] || { echo "the $name profile lists a missing module: $module"; return 1; }
  done
  for pair in $(desktop_profile_links "$name"); do
    [[ $pair == *:* && -f $DEMIARCH_ROOT/desktops/${pair%%:*} ]] \
      || { echo "the $name profile is missing ${pair%%:*}"; return 1; }
  done
}

# lua_quote TEXT: a double-quoted Lua string.
lua_quote() {
  local text=$1
  text=${text//\\/\\\\}
  text=${text//\"/\\\"}
  text=${text//$'\n'/}
  printf '"%s"' "$text"
}

# desktop_machine_text: print the generated Hyprland machine layer.
desktop_machine_text() {
  local keymap natural index name mode position pair key value number=0 place settings scale
  hardware_ensure
  keymap=${DEMIARCH_KEYMAP:-}
  if [[ -z $keymap && -f /etc/vconsole.conf ]]; then
    keymap=$(sed -n 's/^KEYMAP=//p' /etc/vconsole.conf | head -n1)
  fi
  keymap=${keymap:-us}
  natural=false
  [[ $HW_CHASSIS == laptop && $HW_TOUCHPAD == yes ]] && natural=true

  cat <<'EOF'
-- Hardware: generated by demiArch from this computer.
-- Monitors and graphics settings for this machine live here.
-- The other files are the shared desktop. Delete this file and run
-- "demiarch install hyprland" again to generate it once more.
EOF

  # Cursor size is the visuals layer. Graphics environment variables are this machine.
  if [[ -n $HW_HYPRLAND_ENV ]]; then
    echo
    echo "-- This computer's graphics. Set only when that GPU drives the screens."
    for pair in $HW_HYPRLAND_ENV; do
      key=${pair%%=*}
      value=${pair#*=}
      printf 'hl.env(%s, %s)\n' "$(lua_quote "$key")" "$(lua_quote "$value")"
    done
    if [[ $HW_HYPRLAND_ENV == *LIBVA_DRIVER_NAME=nvidia* ]]; then
      echo 'hl.env("NVD_BACKEND", "direct")'
    fi
  fi

  # A virtual machine with no real GPU keeps software cursors: hardware cursors are often
  # broken on virtual display adapters, with or without 3D. Software rendering is only
  # forced when that adapter has no clear 3D acceleration. Never next to real graphics.
  if hardware_vm_guest_graphics; then
    echo
    if hardware_software_render; then
      echo "-- Virtual machine: draw with the software renderer."
      echo 'hl.env("LIBGL_ALWAYS_SOFTWARE", "1")'
    else
      echo "-- Virtual machine: the virtual GPU has 3D acceleration."
    fi
    echo 'hl.env("WLR_NO_HARDWARE_CURSORS", "1")'
  fi

  echo
  echo "-- Monitors connected when this was generated. Each mode asks for the highest"
  echo "-- refresh rate the monitor lists at its preferred resolution: pinned as"
  echo "-- WIDTHxHEIGHT@HZ when the EDID gives the rate, or \"preferred\" when it can't be read."
  echo "-- Each scale is a clean step (1, 1.25, 1.5 or 2). Change mode or scale here to"
  echo "-- override them."
  if (( HW_MONITOR_COUNT == 0 )); then
    cat <<'EOF'
hl.monitor({
  output = "",
  mode = "preferred",
  position = "auto",
  scale = "1",
})
EOF
  fi
  for index in "${!HW_MONITOR[@]}"; do
    number=$(( number + 1 ))
    # MONITOR_n is "connector mode place". The mode is WIDTHxHEIGHT, or unknown.
    read -r name mode place <<< "${HW_MONITOR[index]}"
    # The EDID adds the highest refresh rate at that resolution ("preferred" when it can't
    # be read), and picks the scale.
    settings=$(hardware_monitor_settings "$name" "$mode" "$place")
    scale=${settings##* }
    mode=${settings% *}
    if [[ $mode == preferred ]]; then mode='"preferred"'; else mode=$(lua_quote "$mode"); fi
    if (( number == 1 )); then position='"0x0"'; else position='"auto-right"'; fi
    cat <<EOF
hl.monitor({
  output = $(lua_quote "$name"),
  mode = $mode,
  position = $position,
  scale = "$scale",
})
EOF
  done

  # Returned to the input layer (the keymap, and whether touchpad scrolling is reversed).
  # It has to come last: a return ends the file.
  cat <<EOF

return {
  keymap = $(lua_quote "$keymap"),
  natural_scroll = $natural,
}
EOF
}

# desktop_machine_drop_vm_block FILE: an older demiArch wrote the virtual machine's software
# renderer into the hardware layer of some real computers (see hardware_detect_virtualization).
# Take those lines out again, after a backup, when this computer has real graphics, or when
# it is a virtual machine whose virtual GPU has 3D acceleration (then the software cursor stays).
desktop_machine_drop_vm_block() {
  local file=$1 tmp user
  grep -qx -- '-- Virtual machine: draw with the software renderer.' "$file" || return 0
  hardware_ensure
  hardware_software_render && return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would take the virtual machine's software renderer out of $file"
    return 0
  fi
  tmp=$(mktemp)
  if hardware_vm_guest_graphics; then
    # Still a virtual machine, but its virtual GPU has 3D acceleration: drop only the
    # software renderer and keep the software cursor.
    sed -e 's/^-- Virtual machine: draw with the software renderer\.$/-- Virtual machine: the virtual GPU has 3D acceleration./' \
      -e '/^hl\.env("LIBGL_ALWAYS_SOFTWARE", "1")$/d' "$file" > "$tmp"
  else
    sed -e '/^-- Virtual machine: draw with the software renderer\.$/d' \
      -e '/^hl\.env("LIBGL_ALWAYS_SOFTWARE", "1")$/d' -e '/^hl\.env("WLR_NO_HARDWARE_CURSORS", "1")$/d' \
      "$file" > "$tmp"
  fi
  user_home_guard "$file"
  user_home_guard "$file.demiarch-tmp"
  user_home_as_account "$file" cp -p "$file" "$file.demiarch-tmp" && managed_backup "$file.demiarch-tmp" >/dev/null
  user_home_write "$file" < "$tmp"
  rm -f "$tmp"
  MANAGED_CHANGED=$(( MANAGED_CHANGED + 1 ))
  echo "took the virtual machine's software renderer out of $file"
}

# desktop_write_machine: write the hardware layer, ~/.config/hypr/hardware.lua. Leave an
# existing file alone unless DEMIARCH_REGENERATE_MACHINE=1, so a later install does not wipe
# an edit.
desktop_write_machine() {
  local home file user group
  home=$(config_home)
  file=$home/.config/hypr/hardware.lua
  if [[ -e $file && -z ${DEMIARCH_REGENERATE_MACHINE:-} ]]; then
    desktop_machine_drop_vm_block "$file"
    printf 'hardware layer already exists, leaving %s\n' "$file"
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    printf 'would write the hardware layer to %s\n' "$file"
    return 0
  fi
  ensure_user_dir "$home/.config/hypr"
  desktop_machine_text | user_home_write "$file"
  if [[ $EUID -eq 0 ]]; then
    user=$(config_user)
    group=$(id -gn "$user")
    chown -h "$user:$group" "$file"
  fi
  printf 'wrote the hardware layer to %s\n' "$file"
}

# desktop_reload_user_systemd HOME: make the desktop account's user manager read newly linked
# or changed user units. Reloaded on every run because a linked drop-in can change in place.
# Without a user bus (fresh install, no login) the next login reads the units anyway.
desktop_reload_user_systemd() {
  local home=$1 user uid runtime bus
  local -a cmd=()
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would run systemctl --user daemon-reload"
    return 0
  fi
  [[ -z ${DEMIARCH_DESTDIR:-} ]] || return 0
  command -v systemctl >/dev/null 2>&1 || return 0
  if [[ $EUID -eq 0 ]]; then
    user=$(config_user) || return 0
    uid=$(id -u "$user" 2>/dev/null) || return 0
    runtime=/run/user/$uid
    bus=unix:path=$runtime/bus
    if [[ $uid != 0 ]]; then
      command -v runuser >/dev/null 2>&1 || return 0
      cmd=(runuser -u "$user" --)
    fi
  else
    uid=$(id -u)
    runtime=${XDG_RUNTIME_DIR:-}
    [[ -n $runtime ]] || runtime=/run/user/$uid
    bus=${DBUS_SESSION_BUS_ADDRESS:-}
    [[ -n $bus ]] || bus=unix:path=$runtime/bus
  fi
  cmd+=(env HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_RUNTIME_DIR="$runtime"
        DBUS_SESSION_BUS_ADDRESS="$bus" systemctl --user daemon-reload)
  if command -v timeout >/dev/null 2>&1; then
    timeout --kill-after=2 10 "${cmd[@]}" </dev/null >/dev/null 2>&1 || true
  else
    "${cmd[@]}" </dev/null >/dev/null 2>&1 || true
  fi
  return 0
}

# desktop_swaync_offset_seed HOME: swaync loads ~/.config/swaync/style.css, which imports this
# file (#384). D-Bus can start swaync before notifications.sh, so install and converge create
# the default here. Publish it atomically and leave any existing file alone.
desktop_swaync_offset_seed() {
  local home=$1 offset=$1/.config/swaync/demiarch-panel-offset.css
  if [[ -e $offset || -L $offset ]]; then return 0; fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would write $offset"
    return 0
  fi
  ensure_user_dir "$(dirname "$offset")" || return 1
  user_home_guard "$offset" || return 1
  # shellcheck disable=SC2016  # the inner shell expands these
  user_home_as_account "$offset" bash -c '
    offset=$1
    tmp=$(mktemp "$(dirname "$offset")/.demiarch-panel-offset-XXXXXX.tmp") || exit 1
    trap "rm -f -- \"$tmp\"" EXIT
    printf "%s\n" "/* demiArch #384: written by notification-clearance.py while a panel is open. */" > "$tmp" || exit 1
    chmod 644 "$tmp" || exit 1
    if ln -T -- "$tmp" "$offset" 2>/dev/null; then exit 0; fi
    [[ -e $offset || -L $offset ]] && exit 0
    echo "could not create $offset" >&2
    exit 1
  ' bash "$offset"
}

# desktop_link_profile NAME: symlink the profile's files into ~/.config. Each link is
# "file in core/desktops:path under ~/.config".
desktop_link_profile() {
  local name=$1 home source pair user_units=0
  home=$(config_home)
  for pair in $(desktop_profile_links "$name"); do
    source=$DEMIARCH_ROOT/desktops/${pair%%:*}
    [[ -f $source ]] || die "the $name profile is missing ${pair%%:*}"
    # Seed the imported file before the stylesheet becomes visible to swaync.
    if [[ ${pair#*:} == swaync/style.css ]]; then desktop_swaync_offset_seed "$home" || return 1; fi
    managed_link "$source" "$home/.config/${pair#*:}"
    [[ ${pair#*:} != systemd/user/* ]] || user_units=1
  done
  (( user_units == 0 )) || desktop_reload_user_systemd "$home"
}

# desktop_remove_retired_links: links earlier versions put in ~/.config for files that are
# gone now (the rofi configs, the rofi backdrop and anchor helpers, and the Waybar config,
# style and helpers that only Waybar read). Only a symlink of ours, one that points into the
# toolbox at that retired file, is removed; a file or a link of the person's own stays.
desktop_remove_retired_links() {
  local home dest target retired
  [[ ${DEMIARCH_KEPT_HOME:-} != 1 ]] || return 0
  home=$(config_home)
  for retired in \
    hypr/rofi-anchor.sh:desktops/shared/hypr/rofi-anchor.sh \
    hypr/rofi-backdrop.sh:desktops/shared/hypr/rofi-backdrop.sh \
    hypr/rofi-backdrop.py:desktops/shared/hypr/rofi-backdrop.py \
    waybar/config.jsonc:desktops/shared/waybar/config.jsonc \
    waybar/style.css:desktops/shared/waybar/style.css \
    waybar/appmenu-slot.sh:desktops/shared/waybar/appmenu-slot.sh \
    waybar/clock-cards.sh:desktops/shared/waybar/clock-cards.sh \
    waybar/clock-locale.sh:desktops/shared/waybar/clock-locale.sh \
    rofi/config.rasi:desktops/shared/rofi/config.rasi \
    rofi/theme.rasi:desktops/shared/rofi/theme.rasi \
    matugen/templates/rofi.rasi:desktops/shared/matugen/templates/rofi.rasi; do
    dest=$home/.config/${retired%%:*}
    [[ -L $dest ]] || continue
    target=$(readlink "$dest")
    [[ $target == "$DEMIARCH_ROOT"/${retired#*:} ]] || continue
    MANAGED_CHANGED=$(( MANAGED_CHANGED + 1 ))
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      printf 'would remove %s (its file is gone)\n' "$dest"
    else
      user_home_guard "$dest" parents
      user_home_as_account "$dest" rm -f "$dest"
      printf 'removed %s (its file is gone)\n' "$dest"
    fi
  done
}

# desktop_link_settings_apps: the shared registry of built-in demiArch settings apps
# (core/desktops/shared/settings-apps/demiarch-ID.desktop, demiArch #33 and #34). Each entry is
# linked into the account's ~/.local/share/applications for desktop tools. The main app launcher
# (app-launcher.py) leaves out the entries that the dA Settings Hub (settings.sh) lists from
# the same files (#604). A new registry file is linked by the next
# converge; a link of ours whose registry file is gone is removed.
desktop_link_settings_apps() {
  local home dir registry source link target
  home=$(config_home)
  dir=$home/.local/share/applications
  registry=$DEMIARCH_ROOT/desktops/shared/settings-apps
  [[ -d $registry ]] || return 0
  for source in "$registry"/demiarch-*.desktop; do
    [[ -f $source ]] || continue
    managed_link "$source" "$dir/${source##*/}"
  done
  if [[ -f $DEMIARCH_ROOT/packages/local-assistant/demiarch-local-assistant.desktop ]]; then
    managed_link "$DEMIARCH_ROOT/packages/local-assistant/demiarch-local-assistant.desktop" \
      "$dir/demiarch-local-assistant.desktop"
  fi
  for link in "$dir"/demiarch-*.desktop; do
    [[ -L $link ]] || continue
    target=$(readlink "$link")
    [[ $target == */desktops/shared/settings-apps/${link##*/} ]] || continue
    [[ -f $registry/${link##*/} ]] && continue
    [[ ${DEMIARCH_KEPT_HOME:-} != 1 ]] || continue
    MANAGED_CHANGED=$(( MANAGED_CHANGED + 1 ))
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      printf 'would remove %s (its settings app is gone)\n' "$link"
    else
      user_home_guard "$link" parents
      user_home_as_account "$link" rm -f "$link"
      printf 'removed %s (its settings app is gone)\n' "$link"
    fi
  done
}

# desktop_mode_migrate NAME: Floating and Tiling are two modes of one desktop, and the mode in
# use is kept in the account's ~/.local/state/demiarch/desktop-mode ("demiarch mode" writes it).
# An install from before that file existed has its choice only in where ~/.config/hypr/mode.lua
# points, so before the links change that choice is saved there, and never over an existing
# file. When a desktop was asked for by name (converge --profile floating|tiling, passed on as
# DEMIARCH_PROFILE_EXPLICIT=1) the saved mode becomes that desktop's mode.
desktop_mode_migrate() {
  local name=$1 home file target previous='' user group
  [[ $name == floating || $name == tiling ]] || return 0
  home=$(config_home)
  # The same place "demiarch mode" and mode-common.lua use.
  file=${XDG_STATE_HOME:-$home/.local/state}/demiarch/desktop-mode
  if [[ ${DEMIARCH_PROFILE_EXPLICIT:-} == 1 ]]; then
    if [[ -f $file && $(head -n 1 "$file" | tr -d '[:space:]') == "$name" ]]; then return 0; fi
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      echo "would save the desktop mode $name in $file (--profile $name)"
      return 0
    fi
    ensure_user_dir "$(dirname "$file")"
    printf '%s\n' "$name" | user_home_write "$file"
    if [[ $EUID -eq 0 ]]; then
      user=$(config_user); group=$(id -gn "$user"); chown -h "$user:$group" "$file"
    fi
    echo "saved the desktop mode $name in $file"
    return 0
  fi
  if [[ -e $file ]]; then
    # An install from before the rename may have saved the old name "standard": it is Floating now.
    [[ $(head -n 1 "$file" | tr -d '[:space:]') == standard ]] || return 0
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      echo "would rename the saved desktop mode standard to floating in $file"
      return 0
    fi
    printf '%s\n' floating | user_home_write "$file"
    if [[ $EUID -eq 0 ]]; then
      user=$(config_user); group=$(id -gn "$user"); chown -h "$user:$group" "$file"
    fi
    echo "renamed the saved desktop mode standard to floating in $file"
    return 0
  fi
  target=$(readlink "$home/.config/hypr/mode.lua" 2>/dev/null) || return 0
  case $target in
    */desktops/floating/*|*/desktops/standard/*) previous=floating ;;
    */desktops/tiling/*|*/desktops/native/*) previous=tiling ;;
    *) return 0 ;;
  esac
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would keep this install's desktop mode $previous in $file"
    return 0
  fi
  ensure_user_dir "$(dirname "$file")"
  printf '%s\n' "$previous" | user_home_write "$file"
  if [[ $EUID -eq 0 ]]; then
    user=$(config_user); group=$(id -gn "$user"); chown -h "$user:$group" "$file"
  fi
  echo "kept this install's desktop mode $previous in $file"
}

# desktop_apply NAME: put a profile in place for the account, including the hardware layer
# and the settings apps of the main launcher.
desktop_apply() {
  local name=$1
  desktop_profile_get "$name" title >/dev/null || die "there is no desktop profile called $name"
  name=$(desktop_profile_name "$name")
  desktop_mode_migrate "$name"
  desktop_link_profile "$name"
  desktop_remove_retired_links
  desktop_link_settings_apps
  desktop_write_machine
}

# desktop_nvidia_modeset: NVIDIA needs modeset or Hyprland has no display. The open driver
# package usually ships this itself; write it if nothing has.
desktop_nvidia_modeset() {
  local file=$DEMIARCH_DESTDIR/etc/modprobe.d/nvidia-demiarch.conf
  hardware_ensure
  [[ -n $HW_NVIDIA_DRIVER ]] || return 0
  # Ours is already there, or the driver package set both options itself.
  if [[ ! -f $file ]] && grep -Rqs 'nvidia_drm.*modeset=1' \
      "$DEMIARCH_DESTDIR/etc/modprobe.d" "$DEMIARCH_DESTDIR/usr/lib/modprobe.d" 2>/dev/null \
      && grep -Rqs 'NVreg_PreserveVideoMemoryAllocations=1' \
      "$DEMIARCH_DESTDIR/etc/modprobe.d" "$DEMIARCH_DESTDIR/usr/lib/modprobe.d" 2>/dev/null; then
    return 0
  fi
  local preserve=''
  # Video memory survives suspend only with this option (and the services below). Arch's
  # nvidia-utils may set it itself (/usr/lib/modprobe.d); then it is not repeated here.
  if ! grep -Rqs 'NVreg_PreserveVideoMemoryAllocations=1' "$DEMIARCH_DESTDIR/usr/lib/modprobe.d" \
      "$DEMIARCH_DESTDIR/etc/modprobe.d" --exclude=nvidia-demiarch.conf 2>/dev/null; then
    preserve=$'options nvidia NVreg_PreserveVideoMemoryAllocations=1 NVreg_TemporaryFilePath=/var/tmp\n'
  fi
  printf 'options nvidia_drm modeset=1\n%s' "$preserve" | managed_text "$file" 644
}

# desktop_nvidia_sleep: nvidia-suspend, -resume and -hibernate save and restore video memory
# around sleep. Without them an NVIDIA desktop hangs about 15 seconds after waking up.
desktop_nvidia_sleep() {
  hardware_ensure
  [[ -n $HW_NVIDIA_DRIVER ]] || return 0
  enable_services nvidia-suspend.service nvidia-resume.service nvidia-hibernate.service
}

# desktop_session_env: variables the Hyprland process itself needs, before it starts.
# hl.env inside the config is too late for the renderer. The login screen runs a small
# wrapper that reads this file, then starts Hyprland.
desktop_session_env() {
  hardware_ensure
  local pair dest=$DEMIARCH_DESTDIR
  {
    echo '# Generated by demiArch. Read by the Hyprland session before it starts.'
    if hardware_vm_guest_graphics; then
      hardware_software_render && echo 'LIBGL_ALWAYS_SOFTWARE=1'
      echo 'WLR_NO_HARDWARE_CURSORS=1'
    fi
    for pair in $HW_HYPRLAND_ENV; do
      printf '%s\n' "$pair"
    done
    if [[ $HW_HYPRLAND_ENV == *LIBVA_DRIVER_NAME=nvidia* ]]; then
      echo 'NVD_BACKEND=direct'
    fi
  } | managed_text "$dest/etc/demiarch/session.env" 644
  managed_text "$dest/usr/local/bin/demiarch-session" 755 <<'EOF'
#!/bin/bash
# Start Hyprland with the graphics settings detected for this computer.
#
# ly sends a Wayland session's standard output to its session log, but leaves standard error
# on the login terminal. On logout Xwayland then prints harmless lines there, such as xkbcomp
# warnings and "(EE) could not connect to wayland server". Both streams go to the journal
# instead (systemd-cat -t demiarch-hyprland), or to a log file when the journal cannot be
# reached. The wrapper then replaces itself with Hyprland, so the session keeps the same
# process id, signals and exit status. Standard input stays on the terminal.
set -a
# shellcheck disable=SC1091
[[ -f /etc/demiarch/session.env ]] && source /etc/demiarch/session.env
set +a

# journal_takes_logs: systemd-cat is installed and can reach the journal. Without a journal it
# fails and prints an error, which would land on the terminal, so it is tried once quietly.
journal_takes_logs() {
  command -v systemd-cat >/dev/null 2>&1 || return 1
  systemd-cat -t demiarch-hyprland </dev/null >/dev/null 2>&1
}

# session_log_file: the fallback log, STATE/demiarch/session.log, where STATE is
# XDG_STATE_HOME or HOME/.local/state. Printed when its folder can be made and written to.
session_log_file() {
  local state=${XDG_STATE_HOME:-}
  if [[ -z $state ]]; then
    [[ -n ${HOME:-} ]] || return 1
    state=${HOME:-}/.local/state
  fi
  mkdir -p -- "$state/demiarch" 2>/dev/null || return 1
  [[ -w $state/demiarch ]] || return 1
  printf '%s\n' "$state/demiarch/session.log"
}

if journal_takes_logs; then
  # The process substitution keeps running after the exec below and passes everything on.
  exec > >(exec systemd-cat -t demiarch-hyprland) 2>&1
elif log_file=$(session_log_file) && [[ -n $log_file ]]; then
  exec >>"$log_file" 2>&1
fi

if [[ -x /usr/bin/start-hyprland ]]; then exec /usr/bin/start-hyprland "$@"
else exec /usr/bin/Hyprland "$@"
fi
EOF
  desktop_hyprland_entry | managed_text "$dest/usr/share/wayland-sessions/demiarch-hyprland.desktop" 644
}

# desktop_hyprland_entry: the login screen entry that starts demiArch's Hyprland session.
desktop_hyprland_entry() {
  cat <<'EOF'
[Desktop Entry]
Name=Hyprland
Comment=demiArch desktop
Exec=/usr/local/bin/demiarch-session
Type=Application
DesktopNames=Hyprland
EOF
}

# desktop_install_hyprland: what the hyprland module runs after its packages are in place.
# Without DEMIARCH_PROFILE it puts the floating desktop in place.
desktop_install_hyprland() {
  local profile
  profile=$(desktop_profile_name "${DEMIARCH_PROFILE:-floating}")
  [[ $profile == none ]] && return 0
  desktop_apply "$profile"
  desktop_nvidia_modeset
  desktop_nvidia_sleep
  desktop_session_env
  desktop_cursor_setup
  desktop_os_release
  desktop_agent_guide
}

# desktop_os_release: the system calls itself demiArch. /etc/os-release (which wins over Arch's
# /usr/lib/os-release, so pacman updates do not undo it) is Arch's file with NAME and PRETTY_NAME
# changed, plus VERSION_ID, VERSION_CODENAME and the HOME_URL, DOCUMENTATION_URL and
# BUG_REPORT_URL fields. PRETTY_NAME is "demiArch <version> (<Codename>)",
# e.g. "demiArch 0.1.22 (Primavera)", so fastfetch's OS label shows the version and codename; it
# falls back to "demiArch <version>" without a codename and to "demiArch" when the version is
# unknown. VERSION_CODENAME is the lowercase codename, as the os-release spec asks, and is left out
# when there is none. ID stays arch (and so does ID_LIKE, BUILD_ID and the rest): programs decide
# what to do from ID, and the demiArch name has capital letters that ID= must not have. A file of
# your own there (no demiArch marker) is left alone. Follows Arch's file on every converge.
desktop_os_release() {
  local base=$DEMIARCH_DESTDIR/usr/lib/os-release file=$DEMIARCH_DESTDIR/etc/os-release
  local version codename pretty lower
  [[ -f $base ]] || return 0
  if [[ -e $file && ! -L $file ]] && ! grep -q '^# Written by demiArch' "$file"; then return 0; fi
  version=$(demiarch_version 2>/dev/null)
  codename=$(demiarch_codename)
  lower=${codename,,}
  if [[ -z $version || $version == unknown ]]; then
    pretty='demiArch'
  elif [[ -n $codename ]]; then
    pretty="demiArch $version ($codename)"
  else
    pretty="demiArch $version"
  fi
  {
    printf '# Written by demiArch from /usr/lib/os-release: only NAME, PRETTY_NAME, %s\n' \
      "VERSION_ID, VERSION_CODENAME and the home, documentation and bug report URLs differ."
    awk -v version="$version" -v pretty="$pretty" -v lower="$lower" '
      function put(key, value) { print key "=\"" value "\""; seen[key] = 1 }
      /^NAME=/             { put("NAME", "demiArch"); next }
      /^PRETTY_NAME=/      { put("PRETTY_NAME", pretty); next }
      /^VERSION_ID=/       { put("VERSION_ID", version); next }
      /^VERSION_CODENAME=/ { if (lower != "") put("VERSION_CODENAME", lower); next }
      /^HOME_URL=/          { put("HOME_URL", "https://github.com/berition/demiArch"); next }
      /^DOCUMENTATION_URL=/ {
        put("DOCUMENTATION_URL", "https://github.com/berition/demiArch/tree/main/docs"); next }
      /^BUG_REPORT_URL=/    {
        put("BUG_REPORT_URL", "https://github.com/berition/demiArch/issues"); next }
      { print }
      END {
        if (!("HOME_URL" in seen)) put("HOME_URL", "https://github.com/berition/demiArch")
        if (!("DOCUMENTATION_URL" in seen))
          put("DOCUMENTATION_URL", "https://github.com/berition/demiArch/tree/main/docs")
        if (!("BUG_REPORT_URL" in seen))
          put("BUG_REPORT_URL", "https://github.com/berition/demiArch/issues")
        if (!("PRETTY_NAME" in seen)) put("PRETTY_NAME", pretty)
        if (!("VERSION_ID" in seen)) put("VERSION_ID", version)
        if (lower != "" && !("VERSION_CODENAME" in seen)) put("VERSION_CODENAME", lower)
      }
    ' "$base"
  } | managed_text "$file" 644
}

# desktop_agent_guide: the guide local AI agents read on an installed system (#705).
# Runs on install and on every converge with the hyprland module.
desktop_agent_guide() {
  local source=$DEMIARCH_ROOT/docs/AGENTS.md
  # In a checkout the docs are beside core/; the installed toolbox has docs/ inside it.
  [[ -f $source ]] || source=$DEMIARCH_ROOT/../docs/AGENTS.md
  if [[ ! -f $source ]]; then
    warn "the agent guide is missing: $DEMIARCH_ROOT/docs/AGENTS.md"
    return 0
  fi
  managed_file "$source" "$DEMIARCH_DESTDIR/usr/share/doc/demiarch/AGENTS.md" 644
}

# desktop_cursor_setup: the cursor theme is Adwaita (the adwaita-cursors package of the
# hyprland module), which visuals.lua and autostart.lua set; demiarch-cursor draws the pointer
# while it is loaded. Earlier versions downloaded the GoogleDot-Black cursor theme into the
# account's ~/.local/share/icons, and nothing uses it any more, so a copy left by an earlier
# version is removed on every converge (also ~/.icons, where cursor themes are looked up too).
# Only that folder is removed; other cursor themes in the same place stay.
desktop_cursor_setup() {
  local home dir theme
  home=$(config_home)
  for dir in "$home/.local/share/icons" "$home/.icons"; do
    theme=$dir/GoogleDot-Black
    [[ -e $theme || -L $theme ]] || continue
    if [[ ${DEMIARCH_KEPT_HOME:-} == 1 ]]; then
      echo "keeping the GoogleDot-Black cursor theme $theme in the existing home"
      continue
    fi
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would remove the unused GoogleDot-Black cursor theme $theme"; continue; fi
    user_home_guard "$theme" parents
    if user_home_as_account "$theme" rm -rf -- "$theme"; then
      echo "removed the unused GoogleDot-Black cursor theme $theme"
    else
      warn "could not remove the unused GoogleDot-Black cursor theme $theme"
    fi
  done
  # The demiarch Xcursor theme (#517): XWayland and legacy apps that draw their own cursor
  # use XCURSOR_THEME, so write ~/.local/share/icons/demiarch from the demiarch-cursor shapes
  # and the current matugen palette on every install/converge. A failure only warns.
  local gen=$DEMIARCH_ROOT/desktops/shared/hypr/cursor-theme-gen.sh
  if [[ -f $gen ]]; then
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      echo "would write the demiarch cursor theme to $home/.local/share/icons/demiarch"
    else
      user_home_guard "$home/.local/share/icons/demiarch" parents
      if ! user_home_as_account "$home/.local/share/icons" env HOME="$home" XDG_DATA_HOME="$home/.local/share" XDG_CONFIG_HOME="$home/.config" bash "$gen" >/dev/null; then
        warn "could not write the demiarch cursor theme"
      fi
    fi
  fi
  return 0
}

# desktop_ly_config SRC DEST: install the default ly config SRC at DEST, with the settings
# saved by ly-settings.sh (DEST.demiarch-overrides) applied on top. Without saved settings it
# is managed_file. A symlink in place of the saved settings is ignored.
desktop_ly_config() {
  local src=$1 dest=$2 overrides=$2.demiarch-overrides tmp line key value
  if [[ -L $overrides || ! -f $overrides ]]; then
    managed_file "$src" "$dest" 644
    return
  fi
  tmp=$(mktemp "${TMPDIR:-/tmp}/demiarch-ly.XXXXXX")
  cp "$src" "$tmp"
  while IFS= read -r line || [[ -n $line ]]; do
    [[ $line =~ ^[[:space:]]*# || $line != *=* ]] && continue
    key=${line%%=*}
    key=${key//[[:space:]]/}
    value=${line#*=}
    value=${value#"${value%%[![:space:]]*}"}
    case $key in
      animation|animation_frame_delay|animation_timeout_sec|bg|fg|border_fg|error_bg|error_fg|\
      colormix_col1|colormix_col2|colormix_col3|default_input|clock|bigclock|bigclock_12hr|\
      bigclock_seconds|hide_borders|hide_key_hints|blank_box|numlock) ;;
      *) continue ;;
    esac
    if grep -qE "^[[:space:]]*${key}[[:space:]]*=" "$tmp"; then
      # The value comes through the environment and is joined literally, so &, \ and
      # other characters in it (clock formats) are kept as they are.
      LY_OVERRIDE_KEY="$key" LY_OVERRIDE_VAL="$value" awk '
        !done && $0 !~ /^[[:space:]]*#/ && $0 ~ "^[[:space:]]*" ENVIRON["LY_OVERRIDE_KEY"] "[[:space:]]*=" {
          print substr($0, 1, index($0, "=")) " " ENVIRON["LY_OVERRIDE_VAL"]; done=1; next }
        { print }' "$tmp" > "$tmp.new" && mv "$tmp.new" "$tmp"
    else
      printf "%s = %s\n" "$key" "$value" >> "$tmp"
    fi
  done < "$overrides"
  managed_file "$tmp" "$dest" 644
  rm -f "$tmp" "$tmp.new"
}

# desktop_ly_setup: a TUI login that offers the Hyprland session.
# Arch's ly package ships ly@.service. Upstream and the ArchWiki enable it on tty2 and
# disable getty@tty2.service, because both would otherwise own that TTY. Sessions in
# /usr/share/wayland-sessions also holds the hyprland package's own entries, so the config
# points ly at /etc/ly/wayland-sessions instead, which holds only demiarch-hyprland.desktop.
desktop_ly_setup() {
  local src=$DEMIARCH_ROOT/packages/ly/config.ini
  local startup=$DEMIARCH_ROOT/packages/ly/demiarch-startup.sh
  [[ -f $src ]] || die "missing the default ly config: $src"
  [[ -f $startup ]] || die "missing the ly startup script: $startup"
  # The calm solid dA purple login (#140), in the wallpaper palette. Settings changed with
  # the Login Screen settings are kept in config.ini.demiarch-overrides and applied again here,
  # so converge does not undo them.
  desktop_ly_config "$src" "$DEMIARCH_DESTDIR/etc/ly/config.ini"
  # ly's start_cmd. It runs the ly package's own /etc/ly/startup.sh, then colors the palette
  # of ly's own virtual console when the background is static.
  managed_file "$startup" "$DEMIARCH_DESTDIR/etc/ly/demiarch-startup.sh" 755
  desktop_ly_sessions
  desktop_ly_first_user
  # ly@tty2.service already Conflicts= with getty on the same TTY; disabling getty avoids a
  # race. Disable a leftover sddm unit if an older install still has it, so only ly greets.
  desktop_disable_unit getty@tty2.service
  if [[ -e $DEMIARCH_DESTDIR/usr/lib/systemd/system/sddm.service ]]; then
    desktop_disable_unit sddm.service
  fi
  desktop_quiet_console
}

# desktop_ly_first_user: on a machine where nobody has logged in through ly yet, ly 1.4.1
# shows the first account it lists, which is root (always listed, and first in passwd), so
# with the password field focused a typed password would be tried for root, which is locked.
# ly reads the last login from /etc/ly/save.txt: the first line is an index into the
# "account:session" lines below it, and a saved account brings back its saved session.
# ly records the newest session (demiArch's Hyprland, index 1 after shell) only for the
# account selected while sessions load, which is root, so every other account keeps
# session 0, the shell. Writing "0" and "<account>:1" before any save file exists selects
# the desktop account with Hyprland. The account lines replace only ly's saved list; the
# login list still comes from passwd. A save.txt or save.ini already there is never touched.
desktop_ly_first_user() {
  local dir=$DEMIARCH_DESTDIR/etc/ly user
  [[ -e $dir/save.txt || -L $dir/save.txt || -e $dir/save.ini || -L $dir/save.ini ]] && return 0
  user=$(config_user) || return 0
  desktop_ly_user_index "$user" >/dev/null || return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    printf 'would write %s\n' "$dir/save.txt"
    return 0
  fi
  as_root install -d "$dir"
  printf '0\n%s:1\n' "$user" | as_root tee "$dir/save.txt" >/dev/null
  as_root chmod 644 "$dir/save.txt"
  printf 'wrote %s\n' "$dir/save.txt"
}

# desktop_ly_user_index USER: USER's place in the account list ly 1.4.1 builds from passwd:
# root, accounts with a UID from UID_MIN to UID_MAX in login.defs (1000 to 60000 when that
# cannot be read), and systemd-homed accounts (60001 to 60513), in passwd order.
desktop_ly_user_index() {
  local user=$1 defs=$DEMIARCH_DESTDIR/etc/login.defs uid_min='' uid_max='' key value
  if [[ -r $defs ]]; then
    while read -r key value _; do
      case $key in
        UID_MIN) [[ $value =~ ^[0-9]+$ ]] && uid_min=$value ;;
        UID_MAX) [[ $value =~ ^[0-9]+$ ]] && uid_max=$value ;;
      esac
    done < "$defs"
  fi
  if [[ -z $uid_min && -z $uid_max ]]; then uid_min=1000; uid_max=60000; fi
  getent passwd | awk -F: -v user="$user" -v lo="${uid_min:-0}" -v hi="${uid_max:-0}" '
    $1 == "" { next }
    $3 == 0 || ($3 >= lo && $3 <= hi) || ($3 >= 60001 && $3 <= 60513) {
      if ($1 == user) { print n; found = 1; exit }
      n++
    }
    END { if (!found) exit 1 }
  '
}

# desktop_ly_sessions: the folder ly reads its Wayland sessions from, holding only
# demiarch-hyprland.desktop. /usr/share/wayland-sessions also has the hyprland package's
# hyprland.desktop and hyprland-uwsm.desktop, and package upgrades put those back, so ly is
# pointed here instead and lists one Hyprland (#236). Anything else in the folder is removed,
# and a link or file in its place is replaced by the folder. The entry in
# /usr/share/wayland-sessions stays, for other login screens and for detecting the desktop.
desktop_ly_sessions() {
  local dir=$DEMIARCH_DESTDIR/etc/ly/wayland-sessions entry
  if [[ -L $dir || ( -e $dir && ! -d $dir ) ]]; then
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      printf 'would replace %s with a folder\n' "$dir"
    else
      managed_backup "$dir"
    fi
  fi
  desktop_hyprland_entry | managed_text "$dir/demiarch-hyprland.desktop" 644
  [[ -d $dir && ! -L $dir ]] || return 0
  while IFS= read -r -d '' entry; do
    [[ ${entry##*/} != demiarch-hyprland.desktop ]] || continue
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      printf 'would remove %s\n' "$entry"
      continue
    fi
    as_root rm -rf -- "$entry"
    printf 'removed %s\n' "$entry"
  done < <(find "$dir" -mindepth 1 -maxdepth 1 -print0)
}

# desktop_quiet_console: kernel messages (an AMD-Vi or USB notice, say) stay in the journal
# instead of printing over the login screen. Only errors worse than "error" reach the console.
# A sysctl drop-in, so no boot loader edit; applied now on a running system.
desktop_quiet_console() {
  local file=$DEMIARCH_DESTDIR/etc/sysctl.d/20-demiarch-quiet-printk.conf
  printf '# demiArch: keep kernel messages off the console (they print over the login screen).\nkernel.printk = 3 3 3 3\n' \
    | managed_text "$file" 644
  [[ -n ${DEMIARCH_DRY_RUN:-} || -n ${DEMIARCH_DESTDIR:-} ]] && return 0
  as_root sysctl -q --system >/dev/null 2>&1 || true
}

# desktop_disable_unit UNIT: disable a system unit unless it already is.
desktop_disable_unit() {
  local state
  state=$(systemctl is-enabled "$1" 2>/dev/null || true)
  case $state in disabled|masked|static) return 0 ;; esac
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would disable $1"; return 0; fi
  as_root systemctl disable "$1" || true
}

# desktop_user_dirs: the usual folders (Documents, Downloads, Pictures), as that account.
desktop_user_dirs() {
  local user home
  user=$(config_user)
  home=$(config_home "$user")
  # Done before: xdg-user-dirs-update has written its list of folders.
  [[ -f $home/.config/user-dirs.dirs ]] && return 0
  [[ -n ${DEMIARCH_DRY_RUN:-} ]] && { echo "would create the default home folders"; return 0; }
  command -v xdg-user-dirs-update >/dev/null || return 0
  if [[ $EUID -eq 0 ]]; then
    runuser -u "$user" -- env HOME="$home" xdg-user-dirs-update || warn "could not create the default home folders"
  else
    xdg-user-dirs-update || warn "could not create the default home folders"
  fi
}

# ──────────────────────────────────────────────────────────────────────────── brave origin ──
# browser_brave_origin_setup: what the brave-origin module runs after brave-origin-bin is in.
#   - the toolbar color watcher: matugen writes ~/.local/state/demiarch/brave-color, a root
#     path unit notices, and demiarch-browser-color puts it into /etc/brave/policies/managed
#     (root 0755 folders, root 0644 color.json). No sudo rule, nothing the account can write.
#   - the default extensions (a policy file, extensions.json), a starting color, and on NVIDIA the flag against black fullscreen video.
#   - Brave Origin as the default browser, unless the account already picked another one.
browser_brave_origin_setup() {
  local user home group dest=$DEMIARCH_DESTDIR unit
  user=$(config_user)
  home=$(config_home "$user")
  managed_file "$DEMIARCH_ROOT/packages/browser/demiarch-browser-color" \
    "$dest/usr/local/sbin/demiarch-browser-color" 755
  managed_text "$dest/etc/systemd/system/demiarch-browser-color.service" 644 <<EOF2
[Unit]
Description=Brave Origin toolbar color from $user's wallpaper

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/demiarch-browser-color $user
ProtectSystem=strict
ReadWritePaths=-/etc/brave
ProtectHome=read-only
PrivateTmp=yes
PrivateNetwork=yes
NoNewPrivileges=yes
EOF2
  managed_text "$dest/etc/systemd/system/demiarch-browser-color.path" 644 <<EOF2
[Unit]
Description=Watch $user's wallpaper color for Brave Origin

[Path]
PathChanged=$home/.local/state/demiarch/brave-color
Unit=demiarch-browser-color.service

[Install]
WantedBy=multi-user.target
EOF2

  browser_newtab_setup
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would set up the Brave policy folders, the starting color, the default settings and the default browser"
    enable_services demiarch-browser-color.path
    return 0
  fi

  # The policy folders, root 0755, before the path unit's sandbox needs them to exist.
  local dir
  for dir in "$dest/etc/brave" "$dest/etc/brave/policies" "$dest/etc/brave/policies/managed"; do
    if [[ -L $dir || ( -e $dir && ! -d $dir ) ]]; then as_root rm -rf -- "$dir"; fi
    as_root install -d -m 0755 "$dir"
    as_root chmod 0755 "$dir"
    [[ $EUID -eq 0 ]] && chown root:root "$dir"
  done
  if [[ ! -f $dest/etc/brave/policies/managed/color.json ]]; then
    printf '{"BrowserThemeColor": "#131318", "BrowserColorScheme": "device"}\n' \
      | managed_text "$dest/etc/brave/policies/managed/color.json" 644
  fi

  # Default extensions, installed by Brave itself from the Chrome Web Store (a machine policy,
  # so they arrive on the first start with the internet): Vimium, Enhancer for YouTube and
  # Dark Reader, with their own default settings. A separate file from color.json, so the color
  # helper never touches it.
  managed_file "$DEMIARCH_ROOT/packages/browser/extensions.json" \
    "$dest/etc/brave/policies/managed/extensions.json" 644

  ensure_user_dir "$home/.local/state/demiarch"
  as_root systemctl daemon-reload 2>/dev/null || true
  enable_services demiarch-browser-color.path
  # On a running system (not the installer's chroot), start watching now.
  if [[ -d /run/systemd/system ]] && ! systemd-detect-virt -q --chroot 2>/dev/null; then
    as_root systemctl start demiarch-browser-color.path 2>/dev/null || true
  fi

  # Chromium on NVIDIA can go black in real fullscreen through Wayland color
  # management. The AUR launcher reads its flags from this file.
  hardware_ensure
  if [[ -n $HW_NVIDIA_DRIVER && ! -e $home/.config/brave-origin-flags.conf ]]; then
    ensure_user_dir "$home/.config"
    printf '# Brave Origin flags, one per line. On NVIDIA, Wayland color management can make\n# real fullscreen go black (hyprwm/Hyprland#12120).\n--disable-features=WaylandWpColorManagerV1\n' \
      | user_home_write "$home/.config/brave-origin-flags.conf"
    if [[ $EUID -eq 0 ]]; then group=$(id -gn "$user"); chown -h "$user:$group" "$home/.config/brave-origin-flags.conf"; fi
  fi

  # Brave Origin defaults that follow demiArch until the user changes them (#593).
  browser_brave_origin_defaults

  # The default browser, unless the account chose one that is not Firefox.
  command -v xdg-mime >/dev/null || return 0
  local current
  current=$(desktop_as_user xdg-mime query default x-scheme-handler/https 2>/dev/null || true)
  if [[ -z $current || $current == firefox.desktop ]]; then
    for unit in x-scheme-handler/http x-scheme-handler/https text/html application/xhtml+xml; do
      desktop_as_user xdg-mime default brave-origin.desktop "$unit" || true
    done
    echo "Brave Origin is the default browser"
  fi
}

# browser_brave_origin_defaults: the Brave Origin defaults from
# desktops/shared/brave/defaults.json (#593).
#   - recommended policies in /etc/brave/policies/recommended/demiarch.json, which the user
#     can still change in Brave;
#   - initial_preferences next to Brave Origin's program, which seeds a new profile;
#   - the other settings merged into an existing profile, only for keys the user has not
#     changed and only while Brave is closed (brave_defaults.py).
# A problem here is a warning, never a failed install or update.
browser_brave_origin_defaults() {
  local dir=$DEMIARCH_ROOT/desktops/shared/brave dest=$DEMIARCH_DESTDIR home initial
  command -v python3 >/dev/null || { warn "python3 is missing, so the Brave Origin defaults were not applied"; return 0; }
  python3 "$dir/brave_defaults.py" policies \
    | managed_text "$dest/etc/brave/policies/recommended/demiarch.json" 644 || true

  initial=$dest/opt/brave-origin-bin/initial_preferences
  if [[ -d $dest/opt/brave-origin-bin ]]; then
    python3 "$dir/brave_defaults.py" initial | managed_text "$initial" 644 || true
  fi

  home=$(config_home "$(config_user)" 2>/dev/null) || return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    desktop_as_user env HOME="$home" python3 "$dir/brave_defaults.py" apply --dry-run || true
    return 0
  fi
  desktop_as_user env HOME="$home" python3 "$dir/brave_defaults.py" apply ||
    warn "could not apply the Brave Origin defaults"
  return 0
}

# browser_newtab_setup: install the themed new-tab page, its socket units and its
# homepage policy. The account's own choice turns the policy and the units on or off.
browser_newtab_setup() {
  local src=$DEMIARCH_ROOT/packages/browser/newtab dest=${DEMIARCH_DESTDIR:-} home state user
  local helper=$src/newtab.py uid runtime
  local -a env_args=()
  [[ -f $helper ]] || return 0
  user=$(config_user)
  home=$(config_home "$user")
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would install the themed new-tab page and demiarch-newtab.socket"
    if [[ -e $home/.local/state/demiarch/newtab-migrated ]]; then return 0; fi
    if [[ -e $home/.config/systemd/user/matugen-gradient-server.service ||
          -e $home/.config/systemd/user/matugen-gradient.path ||
          -e $home/.config/systemd/user/matugen-gradient.service ]]; then
      echo "would migrate the previous new-tab server to demiarch-newtab.socket"
    else
      echo "would enable demiarch-newtab.socket and write the Brave homepage policy"
    fi
    return 0
  fi

  managed_file "$src/index.html" "$dest/usr/share/demiarch/newtab/index.html" 644
  managed_file "$src/server.py" "$dest/usr/share/demiarch/newtab/server.py" 644
  managed_file "$src/demiarch-newtab-policy" "$dest/usr/local/sbin/demiarch-newtab-policy" 755
  managed_file "$src/demiarch-newtab.socket" "$dest/usr/lib/systemd/user/demiarch-newtab.socket" 644
  managed_file "$src/demiarch-newtab.service" "$dest/usr/lib/systemd/user/demiarch-newtab.service" 644

  env_args=(HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state"
            DEMIARCH_ROOT="$DEMIARCH_ROOT" DEMIARCH_DESTDIR="$dest"
            DEMIARCH_NEWTAB_DEFERRED="${DEMIARCH_NEWTAB_DEFERRED:-}")
  uid=$(id -u "$user" 2>/dev/null || true)
  runtime=${DEMIARCH_RUN_USER_ROOT:-/run/user}/$uid
  if [[ $EUID -eq 0 && $user != root ]]; then
    env_args+=(XDG_RUNTIME_DIR="$runtime" DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime/bus")
  fi

  if ! browser_newtab_user "${env_args[@]}" python3 "$helper" setup; then
    warn "could not set up the themed new-tab page; the next update tries again"
    return 0
  fi
  state=$(browser_newtab_user "${env_args[@]}" python3 "$helper" policy-state) || state=error
  browser_newtab_policy "$state"
}

browser_newtab_user() {
  local user
  user=$(config_user)
  if [[ $EUID -eq 0 && $user != root ]]; then
    runuser -u "$user" -- env "$@"
  else
    env "$@"
  fi
}

# browser_newtab_policy STATE: the privileged half of install, update and rebuild.
browser_newtab_policy() {
  local helper=${DEMIARCH_DESTDIR:-}/usr/local/sbin/demiarch-newtab-policy
  local policy=${DEMIARCH_DESTDIR:-}/etc/brave/policies/recommended/demiarch-newtab.json
  case $1 in
    on)
      if [[ ! -L $policy && -f $policy ]] &&
         [[ $(cat "$policy") == '{"HomepageLocation": "http://127.0.0.1:8741/", "HomepageIsNewTabPage": false}' ]]; then
        return 0
      fi
      browser_newtab_root "$helper" on || warn "could not write the Brave homepage policy"
      ;;
    off)
      if [[ -e $policy || -L $policy ]]; then
        browser_newtab_root "$helper" off || warn "could not remove the Brave homepage policy"
      fi
      ;;
    pending) ;;
    *) warn "could not read the themed new-tab page setting" ;;
  esac
  return 0
}

browser_newtab_root() {
  if [[ $EUID -eq 0 ]]; then
    env SUDO_USER= DEMIARCH_DESTDIR="${DEMIARCH_DESTDIR:-}" "$@"
  elif [[ -n ${DEMIARCH_DESTDIR:-} ]]; then
    env DEMIARCH_DESTDIR="${DEMIARCH_DESTDIR:-}" "$@"
  else
    as_root "$@"
  fi
}

# desktop_files_setup: what the nautilus module runs. GNOME Files is the file manager: folders
# (inode/directory) open in it, unless the account chose another file manager than Thunar (the
# one demiArch used before) or none.
desktop_files_setup() {
  command -v xdg-mime >/dev/null || return 0
  local current
  current=$(desktop_as_user xdg-mime query default inode/directory 2>/dev/null || true)
  if [[ -z $current || $current == thunar.desktop ]]; then
    desktop_as_user xdg-mime default org.gnome.Nautilus.desktop inode/directory || true
  fi
}

# desktop_as_user COMMAND...: run a command as the config account, with its HOME.
desktop_as_user() {
  local user home
  if [[ $EUID -ne 0 ]]; then "$@"; return; fi
  user=$(config_user); home=$(config_home "$user")
  runuser -u "$user" -- env HOME="$home" USER="$user" XDG_CONFIG_HOME="$home/.config" "$@"
}

# ───────────────────────────────────────────────────────────────────────── wallpaper colors ──
# desktop_grok_bot_setup: what the grok-bot module runs after its build tools are in place.
# Builds the app from Cursor's official download, or updates it, as the account. A problem
# (no network, an odd release feed, a failed build) is a warning, never a failed install.
desktop_grok_bot_setup() {
  local helper=$DEMIARCH_ROOT/packages/grok-bot/demiarch-grok-bot-update
  [[ -n ${DEMIARCH_SKIP_PACKAGES:-} ]] && return 0
  [[ -x $helper ]] || { warn "the Grok Bot updater is missing: $helper"; return 0; }
  if ! bash "$helper"; then
    warn "Grok Bot was not installed or updated this time; demiarch converge tries again"
  fi
  return 0
}

# desktop_wallpaper_dir_migrate HOME: run "wallpaper.sh migrate" from this toolbox as the
# account (#457). A dry run only says what it would do. Pictures is the account's
# XDG_PICTURES_DIR when this runs as that account, otherwise HOME/Pictures.
desktop_wallpaper_dir_migrate() {
  local home=$1 script=$DEMIARCH_ROOT/desktops/shared/hypr/wallpaper.sh pics
  [[ -f $script ]] || return 0
  pics=${XDG_PICTURES_DIR:-$home/Pictures}
  [[ $EUID -eq 0 ]] && pics=$home/Pictures
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    if [[ -d $pics/wallpapers || -L $pics/wallpapers ]]; then
      echo "would move $pics/wallpapers to $pics/Wallpapers"
    fi
    return 0
  fi
  [[ -d $home ]] || return 0
  user_home_guard "$pics"
  if [[ $EUID -eq 0 ]]; then
    user_home_as_account "$home/Pictures" env -u XDG_PICTURES_DIR -u XDG_STATE_HOME \
      bash "$script" migrate >/dev/null 2>&1 || warn "could not move $pics/wallpapers to $pics/Wallpapers"
  else
    HOME=$home bash "$script" migrate >/dev/null 2>&1 || warn "could not move $pics/wallpapers to $pics/Wallpapers"
  fi
}

# desktop_colors_setup: what the matugen module runs. The color files matugen rewrites are the
# account's own (real files, not links into the toolbox), so the first copy comes from the
# toolbox here, the first palette, and only when there is none yet.
desktop_colors_setup() {
  local user home pair src dst
  user=$(config_user)
  home=$(config_home "$user")
  for pair in waybar/colors.css waybar/mark.svg swaync/colors.css ghostty/matugen; do
    src=$DEMIARCH_ROOT/desktops/shared/$pair dst=$home/.config/$pair
    [[ -e $dst ]] && continue
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would write the first $dst"; continue; fi
    ensure_user_dir "$(dirname "$dst")"
    user_home_guard "$dst"
    user_home_as_account "$dst" install -m 644 "$src" "$dst"
    [[ $EUID -eq 0 ]] && chown -h "$user:$(id -gn "$user")" "$dst"
  done
  # Also seed existing installs whose swaync colors are already present.
  desktop_swaync_offset_seed "$home" || return 1
  # kitty reads the wallpaper colors through an include; a kitty.conf of your own is left alone.
  dst=$home/.config/kitty/kitty.conf
  if [[ ! -e $dst ]]; then
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would write $dst"
    else
      ensure_user_dir "$(dirname "$dst")"
      printf '# kitty settings. The colors follow the wallpaper (matugen writes matugen.conf).\nfont_family Maple Mono NF\ninclude matugen.conf\n' | user_home_write "$dst"
      [[ $EUID -eq 0 ]] && chown -h "$user:$(id -gn "$user")" "$dst"
    fi
  elif ! grep -q 'include[[:space:]]\+matugen.conf' "$dst"; then
    echo "your kitty.conf has no 'include matugen.conf' line, so kitty keeps its own colors"
  fi
  # Existing installs keep their library in ~/Pictures/wallpapers: move it, and the saved
  # wallpaper paths, to ~/Pictures/Wallpapers before the new folder is made (#457).
  desktop_wallpaper_dir_migrate "$home"
  if [[ -z ${DEMIARCH_DRY_RUN:-} ]]; then
    ensure_user_dir "${XDG_PICTURES_DIR:-$home/Pictures}/Wallpapers"
    ensure_user_dir "$home/.local/state/demiarch"
    # matugen writes the GTK colors here, and does not make the folders itself.
    ensure_user_dir "$home/.config/gtk-4.0"
    ensure_user_dir "$home/.config/gtk-3.0"
  fi
  # Dark GTK menus and file pickers, also for programs that do not see gsettings (#189).
  desktop_gtk_dark_settings "$home"
}

# desktop_gtk_dark_settings HOME: GTK 3 and GTK 4 programs prefer the dark theme, also when they
# start outside the session's gsettings (the xdg-desktop-portal-gtk file chooser, a program
# started before the login set Adwaita-dark) (#189). ~/.config/gtk-3.0/settings.ini gets
# gtk-theme-name=Adwaita-dark and gtk-application-prefer-dark-theme=1, and
# ~/.config/gtk-4.0/settings.ini gets gtk-application-prefer-dark-theme=1, each only when the
# file does not set that key yet. A theme or dark preference set by hand stays, and other
# settings (the icon theme, #89) stay as they are. Runs on install and on every converge.
desktop_gtk_dark_key() {
  local file=$1 key=$2 value=$3 tmp real
  if [[ -e $file || -L $file ]]; then
    if grep -qiE "^[[:space:]]*${key}[[:space:]]*=" "$file" 2>/dev/null; then
      return 0
    fi
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      echo "would add ${key}=${value} to $file"
      return 0
    fi
    # Edit a linked file in place of its target, so the link stays. As root, a link in the
    # home is refused instead (#382).
    user_home_guard "$file"
    real=$(readlink -f "$file")
    tmp=$(mktemp "${TMPDIR:-/tmp}/demiarch-gtk.XXXXXX") || return 0
    if grep -qiE '^[[:space:]]*\[Settings\][[:space:]]*$' "$real"; then
      awk -v line="${key}=${value}" '
        { print }
        !done && tolower($0) ~ /^[[:space:]]*\[settings\][[:space:]]*$/ {
          print line; done = 1
        }' "$real" > "$tmp"
    else
      { printf '[Settings]\n%s=%s\n' "$key" "$value"; cat "$real"; } > "$tmp"
    fi
    user_home_write "$real" < "$tmp" && rm -f "$tmp"
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would write $file with ${key}=${value}"
    return 0
  fi
  ensure_user_dir "$(dirname "$file")"
  printf '[Settings]\n%s=%s\n' "$key" "$value" | user_home_write "$file"
  user_home_chmod 644 "$file"
  if [[ $EUID -eq 0 ]]; then
    chown -h "$(config_user):$(id -gn "$(config_user)")" "$file"
  fi
  return 0
}

desktop_gtk_dark_settings() {
  local home=$1 gtk3 gtk4
  gtk3=$home/.config/gtk-3.0/settings.ini
  gtk4=$home/.config/gtk-4.0/settings.ini
  desktop_gtk_dark_key "$gtk3" gtk-theme-name Adwaita-dark
  desktop_gtk_dark_key "$gtk3" gtk-application-prefer-dark-theme 1
  desktop_gtk_dark_key "$gtk4" gtk-application-prefer-dark-theme 1
}

# ────────────────────────────────────────────────────────────────────────── hyprland plugins ──
# desktop_plugins_setup: what the hyprland-plugins module runs once the build tools are in.
# demiArch builds the plugins itself (desktops/shared/hypr/plugins.sh, from the commits listed in
# desktops/shared/hypr/plugins.manifest) as the account, against the headers of the hyprland package,
# into ~/.local/share/demiarch/plugins. No hyprpm, no root, no sudo, so no password:
#   - demiarch update / converge / rebuild builds the ones that are missing or stale (a plugin is
#     stale when its commit, the Hyprland commit or ABI, or the headers' package versions changed);
#   - at login the ones that match the running Hyprland are loaded, the others are skipped with a
#     notification. Login never builds and never waits, except the first login after a fresh install,
#     which builds them first (desktops/shared/hypr/first-login.sh, #144).
# Until they are built the desktop works the same, just without them: plugins.lua and the floating
# title bars only apply their settings when the plugin is loaded.
desktop_plugins_setup() {
  local profile script user home
  profile=$(desktop_profile_name "${DEMIARCH_PROFILE:-floating}")
  [[ $profile == none ]] && return 0
  script=$DEMIARCH_ROOT/desktops/shared/hypr/plugins.sh
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would build the Hyprland plugins for the $profile desktop from plugins.manifest, as the account, no password"
    return 0
  fi
  if [[ $EUID -ne 0 ]]; then
    "$script" build "$profile" || warn "some Hyprland plugins did not build; run ~/.config/hypr/plugins.sh build to see why"
    return 0
  fi
  user=$(config_user); home=$(config_home "$user")
  desktop_plugins_leave_hyprpm "$user" "$home"
  if systemd-detect-virt -q --chroot 2>/dev/null; then
    echo "the Hyprland plugins are built at the first login on the installed system"
    # A fresh install: first-login.sh may show its "Setting up" screen on the first login. An
    # install that gets first-login.sh through an update never gets this marker (#144).
    if ensure_user_dir "$home/.local/state/demiarch" 2>/dev/null; then
      user_home_write "$home/.local/state/demiarch/first-login-fresh" < /dev/null
      chown -h "$user:$(id -gn "$user")" "$home/.local/state/demiarch/first-login-fresh" 2>/dev/null || true
    fi
    return 0
  fi
  log "Building the Hyprland plugins as $user (no password needed)"
  runuser -u "$user" -- env HOME="$home" USER="$user" LOGNAME="$user" PATH="/usr/local/bin:/usr/bin" DEMIARCH_KEPT_HOME="${DEMIARCH_KEPT_HOME:-}" \
    "$script" build "$profile" \
    || warn "some Hyprland plugins did not build; the desktop works without them. As $user: ~/.config/hypr/plugins.sh build"
}

# desktop_plugins_leave_hyprpm USER HOME: older demiArch built the plugins with hyprpm, which keeps
# them (and a copy of Hyprland's headers) in /var/cache/hyprpm/USER, owned by root. They are not used
# any more. If that folder holds only the two repositories demiArch added (hyprland-plugins and
# dynamic-cursors) it is removed; if USER added other hyprpm repositories it stays, with a warning that
# names them, because hyprpm would load the same plugins a second time. The package hyprpm itself is
# left installed (sudo pacman -Rns hyprpm removes it).
desktop_plugins_leave_hyprpm() {
  local user=$1 home=$2 dir entry name
  local -a others=()
  user_home_guard "$home/.local/state/demiarch/plugins-built" parents
  if [[ ${DEMIARCH_KEPT_HOME:-} != 1 ]]; then
    user_home_as_account "$home/.local/state/demiarch/plugins-built" rm -f -- "$home/.local/state/demiarch/plugins-built"
  elif [[ -e "$home/.local/state/demiarch/plugins-built" || -L "$home/.local/state/demiarch/plugins-built" ]]; then
    managed_backup "$home/.local/state/demiarch/plugins-built" || die "could not back up the plugins-built marker"
  fi
  dir=${DEMIARCH_HYPRPM_CACHE:-/var/cache/hyprpm}/$user
  [[ -d $dir && ! -L $dir ]] || return 0
  for entry in "$dir"/*/; do
    [[ -d $entry ]] || continue
    name=${entry%/}; name=${name##*/}
    case $name in
      headersRoot|hyprland-plugins|dynamic-cursors) ;;
      *) others+=("$name") ;;
    esac
  done
  if (( ${#others[@]} )); then
    warn "hyprpm still has plugin repositories of $user's own in $dir (${others[*]}). demiArch builds hyprland-plugins and dynamic-cursors itself now: run  hyprpm disable  for those plugins there, or they load twice"
    return 0
  fi
  log "Removing the old hyprpm plugin cache $dir (demiArch builds the plugins itself now)"
  rm -rf --one-file-system -- "$dir"
}


# ─────────────────────────────────────────────────────────────── live session refresh (#223) ──
# desktop_refresh_live_session: after converge has put the desktop config in place, a running
# Hyprland session still has the old Waybar (its rendered config is written when Waybar starts),
# and a daemon added to autostart, such as "config-errors.sh watch", is not running until the
# next login. When DEMIARCH_USER has an active Hyprland session, restart Waybar with
# "bar.sh restart" and start "config-errors.sh watch".
#
# Both are started by Hyprland itself (hyprctl dispatch hl.dsp.exec_cmd), not spawned under
# runuser. A process started by runuser lands in a seatless background logind session, and
# everything Waybar later launches (power.sh: Restart, Shut down, Sleep) inherits it, where
# polkit refuses the logind actions (#284). hyprctl only asks the compositor, so it is
# short-lived and may run through runuser; the command Hyprland starts inherits the active
# seat0 session. The session environment is found under /run/user/UID, also when sudo or
# runuser stripped it, and handed to hyprctl and, with env, to the started command. The watcher
# keeps its own single-instance lock, so starting it again does nothing.
# Does nothing on a dry run, with DEMIARCH_DESTDIR, with --skip-configs, without a desktop,
# when the account has no running Hyprland, or when hyprctl is missing. It never starts these
# daemons directly, and never fails converge.

# desktop_lua_quote STRING: STRING as a Lua double-quoted string for hyprctl dispatch.
desktop_lua_quote() {
  local s=$1
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//$'\n'/\\n}
  printf '"%s"' "$s"
}

desktop_refresh_live_session() {
  local user home uid runtime='' run_root inst newest='' sig='' wayland='' bar errors limit
  local bar_failed='' watch_failed=''
  local -a session=() prefix=() start_env=()
  [[ -z ${DEMIARCH_DRY_RUN:-} && -z ${DEMIARCH_DESTDIR:-} && -z ${DEMIARCH_SKIP_CONFIGS:-} ]] || return 0
  [[ ${DEMIARCH_PROFILE:-} != none ]] || return 0
  user=${DEMIARCH_USER:-}
  [[ -n $user ]] || return 0
  home=$(getent passwd "$user" 2>/dev/null | cut -d: -f6) || return 0
  [[ -n $home && -d $home ]] || return 0
  uid=$(id -u "$user" 2>/dev/null) || return 0
  # Only root (sudo demiarch update) or the account itself may act in its session.
  if [[ $EUID -ne 0 && $(id -u) != "$uid" ]]; then return 0; fi

  run_root=${DEMIARCH_RUN_USER_ROOT:-/run/user}
  if [[ -d $run_root/$uid ]]; then
    runtime=$run_root/$uid
  elif [[ -n ${XDG_RUNTIME_DIR:-} && -d $XDG_RUNTIME_DIR && $(stat -c %u "$XDG_RUNTIME_DIR" 2>/dev/null) == "$uid" ]]; then
    runtime=$XDG_RUNTIME_DIR
  fi
  [[ -n $runtime && -d $runtime/hypr ]] || return 0

  # An active session: a Hyprland instance of this account that still has its socket.
  sig=${HYPRLAND_INSTANCE_SIGNATURE:-}
  if [[ -n $sig ]] && ! [[ -S $runtime/hypr/$sig/.socket.sock || -S $runtime/hypr/$sig/.socket2.sock ]]; then
    sig=''
  fi
  if [[ -z $sig ]]; then
    for inst in "$runtime"/hypr/*/; do
      [[ -d $inst ]] || continue
      inst=${inst%/}
      [[ -S $inst/.socket.sock || -S $inst/.socket2.sock ]] || continue
      if [[ -z $newest || $inst -nt $newest ]]; then newest=$inst; fi
    done
    [[ -n $newest ]] || return 0
    sig=${newest##*/}
  fi

  session+=("XDG_RUNTIME_DIR=$runtime" "HYPRLAND_INSTANCE_SIGNATURE=$sig")
  [[ ! -S $runtime/bus ]] || session+=("DBUS_SESSION_BUS_ADDRESS=unix:path=$runtime/bus")
  if [[ -n ${WAYLAND_DISPLAY:-} && -S $runtime/$WAYLAND_DISPLAY ]]; then
    wayland=$WAYLAND_DISPLAY
  else
    local newest_wl=''
    for inst in "$runtime"/wayland-*; do
      [[ -S $inst ]] || continue
      if [[ -z $newest_wl || $inst -nt $newest_wl ]]; then newest_wl=$inst; fi
    done
    [[ -z $newest_wl ]] || wayland=${newest_wl##*/}
  fi
  [[ -z $wayland ]] || session+=("WAYLAND_DISPLAY=$wayland")
  session+=("XDG_CONFIG_HOME=$home/.config")

  bar=$home/.config/hypr/bar.sh
  [[ -x $bar ]] || bar=$DEMIARCH_ROOT/desktops/shared/hypr/bar.sh
  errors=$home/.config/hypr/config-errors.sh
  [[ -x $errors ]] || errors=$DEMIARCH_ROOT/desktops/shared/hypr/config-errors.sh
  clearance=$home/.config/hypr/notification-clearance.py
  [[ -f $clearance ]] || clearance=$DEMIARCH_ROOT/desktops/shared/hypr/notification-clearance.py

  if [[ $EUID -eq 0 && $user != root ]]; then
    command -v runuser >/dev/null 2>&1 || return 0
    prefix=(runuser -u "$user" --)
  fi
  # Without hyprctl the daemons cannot be started by Hyprland. Do not fall back to spawning
  # them here: that would put them in a seatless session again.
  command -v hyprctl >/dev/null 2>&1 || return 0
  limit=${DEMIARCH_LIVE_REFRESH_TIMEOUT:-15}

  start_env=(env HOME="$home" USER="$user" LOGNAME="$user" "${session[@]}")

  # Resident daemons whose code changed since they started are restarted below. Remember
  # which ones were stale (and whether a bar was running) before the bar restart, which
  # replaces the bar either way.
  local stale_bar='' stale_errors='' stale_clearance='' bar_was_running=''
  local -a old_bar_pids=()
  local SESSION_DAEMON_HOME=$home SESSION_DAEMON_RUNTIME=$runtime
  mapfile -t old_bar_pids < <(session_find_procs "$uid" script demiarch-bar.py run)
  if (( ${#old_bar_pids[@]} )) || pgrep -x -u "$uid" waybar >/dev/null 2>&1; then
    bar_was_running=1
  fi
  if [[ -n $(session_daemon_stale_pids "$uid" "$home" script demiarch-bar.py run "hypr/demiarch-bar.py hypr/bar.sh") ]]; then
    stale_bar=1
  fi
  if [[ -n $(session_daemon_stale_pids "$uid" "$home" script config-errors.sh watch "hypr/config-errors.sh") ]]; then
    stale_errors=1
  fi
  if [[ -n $(session_daemon_stale_pids "$uid" "$home" script notification-clearance.py watch "hypr/notification-clearance.py") ]]; then
    stale_clearance=1
  fi

  if [[ -x $bar ]]; then
    desktop_hyprland_exec "${start_env[@]}" "$bar" restart || bar_failed=1
    if [[ -n $bar_failed ]]; then
      warn "Waybar was not restarted; it picks up the new config when it is restarted or at the next login"
    fi
  fi

  # Start the watcher when it is not running yet (or is already fresh, in which case the new
  # process exits on the single-instance lock). A stale watcher is stopped and started once in
  # desktop_restart_stale_daemons below so it does not race with its own lock.
  if [[ -x $errors && -z $stale_errors ]]; then
    desktop_hyprland_exec "${start_env[@]}" "$errors" watch || watch_failed=1
    if [[ -n $watch_failed ]]; then
      warn "the config error watcher was not started; it starts at the next login"
    fi
  fi

  # Same for the notification clearance watcher (#384): start it when it is not running yet
  # (a session from before it existed) or is already fresh; a stale one is restarted below.
  if [[ -f $clearance ]] && command -v python3 >/dev/null 2>&1 && [[ -z $stale_clearance ]]; then
    desktop_hyprland_exec "${start_env[@]}" python3 "$clearance" watch \
      || warn "the notification clearance watcher was not started; it starts at the next login"
  fi

  # Same for the sound output watcher (#605): start it when it is not running yet (a session
  # from before it existed) or is already fresh; a stale one is restarted below.
  sound_watch=$home/.config/hypr/sound.sh
  [[ -x $sound_watch ]] || sound_watch=$DEMIARCH_ROOT/desktops/shared/hypr/sound.sh
  if [[ -x $sound_watch ]] && command -v python3 >/dev/null 2>&1 &&
     [[ -z $(session_daemon_stale_pids "$uid" "$home" script sound.py watch "hypr/sound.py hypr/sound.sh") ]]; then
    desktop_hyprland_exec "${start_env[@]}" "$sound_watch" watch \
      || warn "the sound output watcher was not started; it starts at the next login"
  fi

  desktop_restart_stale_daemons "$uid" "$runtime" "$stale_bar" "$bar_was_running"
  desktop_reload_swaync "$uid"
  return 0
}

# desktop_restart_stale_daemons UID RUNTIME STALE_BAR: restart each demiArch-owned
# resident daemon that is running code from before its files changed, and check the bar that
# was restarted above. Uses the session found by desktop_refresh_live_session.
#
# A stale daemon is stopped (SIGTERM, then SIGKILL) and started again by Hyprland, so it runs
# the new code in the active seat0 session. The config error watcher is only stopped here: the
# "config-errors.sh watch" start above already started a new one unless the old one still held
# its lock, so it is started again only when it is still stale or gone.
# A daemon that does not come back is recorded in the runtime directory for the update prompt.
desktop_restart_stale_daemons() {
  local uid=$1 runtime=$2 stale_bar=$3 bar_was_running=${4:-}
  local SESSION_DAEMON_HOME=$home SESSION_DAEMON_RUNTIME=$runtime
  local name kind script arg files start i
  local -a stale=() failed=()
  local marker
  marker=$(session_daemon_marker "$runtime")
  rm -f "$marker"

  while IFS='|' read -r name kind script arg files start; do
    [[ -n $name ]] || continue
    if [[ $name == bar ]]; then
      if [[ -n $stale_bar ]]; then
        if desktop_daemon_wait "$uid" "$home" "$kind" "$script" "$arg" "$files"; then
          ok "restarted the $name with the updated code"
        else
          # "bar.sh restart" above runs asynchronously and replaces the bar either way. When the
          # bar is still not back with the new code, stop a stale bar that is still running and
          # restart it once more through Hyprland.
          mapfile -t stale < <(session_daemon_stale_pids "$uid" "$home" "$kind" "$script" "$arg" "$files")
          (( ${#stale[@]} == 0 )) || session_stop_pids "${stale[@]}" || true
          read -r -a cmd <<< "$start"
          for i in "${!cmd[@]}"; do
            [[ ${cmd[$i]} == */* ]] && cmd[i]="$home/.config/${cmd[$i]}"
          done
          if desktop_hyprland_exec "${start_env[@]}" "${cmd[@]}" \
              && desktop_daemon_wait "$uid" "$home" "$kind" "$script" "$arg" "$files"; then
            ok "restarted the $name with the updated code"
          else
            failed+=("$name")
            warn "the $name was not restarted with the updated code; log out and back in to start it"
          fi
        fi
      elif [[ -n $bar_was_running && -z ${bar_failed:-} ]]; then
        # "bar.sh restart" runs asynchronously even when the bar's own files did not change.
        # Wait for the replacement bar to come up before converge returns (for example before
        # retheme/matugen signals the bar), and retry once if it did not come back.
        if ! desktop_bar_replaced_wait "$uid" "$home" "$kind" "$script" "$arg" "$files" "${old_bar_pids[@]}"; then
          if ! desktop_daemon_back "$uid" "$home" "$kind" "$script" "$arg" "$files"; then
            read -r -a cmd <<< "$start"
            for i in "${!cmd[@]}"; do
              [[ ${cmd[$i]} == */* ]] && cmd[i]="$home/.config/${cmd[$i]}"
            done
            if ! (desktop_hyprland_exec "${start_env[@]}" "${cmd[@]}" \
                && desktop_daemon_wait "$uid" "$home" "$kind" "$script" "$arg" "$files"); then
              failed+=("$name")
              warn "the $name did not come back after restart; log out and back in to start it"
            fi
          fi
        fi
      fi
      continue
    fi
    mapfile -t stale < <(session_daemon_stale_pids "$uid" "$home" "$kind" "$script" "$arg" "$files")
    (( ${#stale[@]} )) || continue
    if [[ $name == "config error watcher" ]]; then
      session_stop_watcher "$runtime" "$uid" "${stale[@]}"
      # Started above, unless the old watcher still held the lock then.
      if desktop_daemon_back "$uid" "$home" "$kind" "$script" "$arg" "$files"; then
        ok "restarted the $name with the updated code"
        continue
      fi
    else
      session_stop_pids "${stale[@]}" || true
    fi
    read -r -a cmd <<< "$start"
    for i in "${!cmd[@]}"; do
      [[ ${cmd[$i]} == */* ]] && cmd[i]="$home/.config/${cmd[$i]}"
    done
    if desktop_hyprland_exec "${start_env[@]}" "${cmd[@]}"         && desktop_daemon_wait "$uid" "$home" "$kind" "$script" "$arg" "$files"; then
      ok "restarted the $name with the updated code"
    else
      failed+=("$name")
      warn "the $name was not restarted with the updated code; log out and back in to start it"
    fi
  done < <(session_daemon_table)

  if (( ${#failed[@]} )); then
    printf '%s\n' "${failed[@]}" > "$marker" 2>/dev/null || true
  fi
  return 0
}

# desktop_reload_swaync UID: when the running swaync of this session still uses settings from
# before swaync/config.json or swaync/style.css changed, regenerate the rendered config
# (~/.config/demiarch/swaync-config.json, from the swaync/config.json template) and reload
# swaync in place with "swaync-client -R -rs" (config and stylesheet), then record the time,
# so the update prompt does not ask for a log out. swaync/colors.css is not a reason: matugen
# rewrites it on wallpaper changes and reloads swaync itself.
# swaync-client talks to swaync over the session bus, so it runs with the session environment
# found by desktop_refresh_live_session, as the account (runuser when root), under a timeout.
# When swaync is not running there is nothing to reload. When the reload cannot run or fails,
# nothing is recorded and the update prompt still asks for a log out.
# Uses the caller's prefix, session, home, user, runtime and limit.
desktop_reload_swaync() {
  local uid=$1 SESSION_DAEMON_HOME=$home SESSION_DAEMON_RUNTIME=$runtime
  local pid started loaded swaync_stale='' rc=0 marker
  local -a cfg=("$home/.config/swaync/config.json" "$home/.config/swaync/style.css")
  for pid in $(session_find_procs "$uid" exe swaync); do
    started=$(session_proc_start "$pid")
    [[ -n $started ]] || continue
    loaded=$(session_swaync_loaded_at "$started" "$runtime")
    if session_files_changed_after "$loaded" "${cfg[@]}"; then swaync_stale=1; fi
  done
  [[ -n $swaync_stale ]] || return 0
  if ! command -v swaync-client >/dev/null 2>&1; then
    warn "swaync-client is not installed, so swaync was not reloaded; log out and back in to use its new settings"
    return 0
  fi
  # Since #287, login starts swaync with -c ~/.config/demiarch/swaync-config.json, rendered
  # from the ~/.config/swaync/config.json template by notifications.sh. Regenerating that
  # file before the reload is what makes a template change reach the running swaync.
  # A failed render leaves the previous rendered copy, so the reload is skipped and the
  # reload time is not recorded: the update prompt still asks for a log out.
  local renderer='' render_rc=0
  if [[ -f $home/.config/hypr/notifications.sh ]]; then
    renderer=$home/.config/hypr/notifications.sh
  elif [[ -n ${DEMIARCH_ROOT:-} && -f $DEMIARCH_ROOT/desktops/shared/hypr/notifications.sh ]]; then
    renderer=$DEMIARCH_ROOT/desktops/shared/hypr/notifications.sh
  fi
  if [[ -z $renderer ]]; then
    warn "notifications.sh is missing, so the swaync config was not regenerated; log out and back in to use its new settings"
    return 0
  fi
  if command -v timeout >/dev/null 2>&1; then
    timeout --kill-after=2 "$limit" "${prefix[@]}" env HOME="$home" USER="$user" LOGNAME="$user" \
      "${session[@]}" bash "$renderer" render </dev/null >/dev/null 2>&1 || render_rc=$?
  else
    "${prefix[@]}" env HOME="$home" USER="$user" LOGNAME="$user" \
      "${session[@]}" bash "$renderer" render </dev/null >/dev/null 2>&1 || render_rc=$?
  fi
  if (( render_rc != 0 )); then
    warn "the swaync config was not regenerated from its template; log out and back in to use its new settings"
    return 0
  fi
  if command -v timeout >/dev/null 2>&1; then
    timeout --kill-after=2 "$limit" "${prefix[@]}" env HOME="$home" USER="$user" LOGNAME="$user" \
      "${session[@]}" swaync-client -R -rs </dev/null >/dev/null 2>&1 || rc=$?
  else
    "${prefix[@]}" env HOME="$home" USER="$user" LOGNAME="$user" \
      "${session[@]}" swaync-client -R -rs </dev/null >/dev/null 2>&1 || rc=$?
  fi
  if (( rc == 0 )); then
    marker=$(session_swaync_reload_marker "$runtime")
    printf '%s\n' "$(date +%s.%N | awk '{ printf "%.2f", $1 }')" > "$marker" 2>/dev/null || true
    ok "reloaded swaync with the updated settings"
  else
    warn "swaync was not reloaded with its new settings; log out and back in to use them"
  fi
  return 0
}

# desktop_daemon_back UID HOME KIND SCRIPT ARG FILES: true when the daemon is running and
# none of its processes is stale.
desktop_daemon_back() {
  local uid=$1 home=$2 kind=$3 script=$4 arg=$5 files=$6
  local -a running=() stale=()
  mapfile -t running < <(session_find_procs "$uid" "$kind" "$script" "$arg")
  (( ${#running[@]} )) || return 1
  mapfile -t stale < <(session_daemon_stale_pids "$uid" "$home" "$kind" "$script" "$arg" "$files")
  (( ${#stale[@]} == 0 ))
}

# desktop_bar_replaced UID HOME KIND SCRIPT ARG FILES [OLD_PIDS...]: true when a fresh bar
# process is running that was not one of the pre-restart OLD_PIDS.
desktop_bar_replaced() {
  local uid=$1 home=$2 kind=$3 script=$4 arg=$5 files=$6
  shift 6
  local -a running=() stale=()
  local p old is_old
  mapfile -t running < <(session_find_procs "$uid" "$kind" "$script" "$arg")
  (( ${#running[@]} )) || return 1
  mapfile -t stale < <(session_daemon_stale_pids "$uid" "$home" "$kind" "$script" "$arg" "$files")
  (( ${#stale[@]} == 0 )) || return 1
  (( $# )) || return 0
  for p in "${running[@]}"; do
    is_old=0
    for old in "$@"; do
      if [[ $p == "$old" ]]; then
        is_old=1
        break
      fi
    done
    (( is_old )) || return 0
  done
  return 1
}

# desktop_bar_replaced_wait ...: desktop_bar_replaced, retried for up to 5 seconds while the
# replacement bar starts.
desktop_bar_replaced_wait() {
  local i
  for (( i = 0; i < 50; i++ )); do
    desktop_bar_replaced "$@" && return 0
    sleep 0.1
  done
  return 1
}

# desktop_daemon_wait ...: desktop_daemon_back, retried for up to 5 seconds while the new
# process starts.
desktop_daemon_wait() {
  local i
  for (( i = 0; i < 50; i++ )); do
    desktop_daemon_back "$@" && return 0
    sleep 0.1
  done
  return 1
}

# desktop_hyprland_exec COMMAND...: ask the running Hyprland found by
# desktop_refresh_live_session to start COMMAND, so COMMAND inherits that session.
# Uses the caller's prefix, session, home, user and limit.
desktop_hyprland_exec() {
  local rc=0 line quoted dispatch
  line=$(printf '%q ' "$@")
  line=${line% }
  quoted=$(desktop_lua_quote "$line")
  dispatch="hl.dsp.exec_cmd($quoted)"
  if command -v timeout >/dev/null 2>&1; then
    timeout --kill-after=2 "$limit" "${prefix[@]}" env HOME="$home" USER="$user" LOGNAME="$user" \
      "${session[@]}" hyprctl dispatch "$dispatch" </dev/null >/dev/null 2>&1 || rc=$?
  else
    "${prefix[@]}" env HOME="$home" USER="$user" LOGNAME="$user" \
      "${session[@]}" hyprctl dispatch "$dispatch" </dev/null >/dev/null 2>&1 || rc=$?
  fi
  return "$rc"
}

# The default apps' own setup (the terminal, btop, Neovim, Spotify, Vesktop, Steam).
# shellcheck source=core/lib/apps.sh
source "$DEMIARCH_ROOT/lib/apps.sh"
# shellcheck source=core/lib/session-daemons.sh
source "$DEMIARCH_ROOT/lib/session-daemons.sh"
# Installer app choices per category (#596).
# shellcheck source=core/lib/app-choices.sh
source "$DEMIARCH_ROOT/lib/app-choices.sh"

# ───────────────────────────────────────────────────────────── installer app choices (#596) ──
# desktop_vendor_install NAME URL ARGS...: run a vendor's install script as the account, into
# its home. A failure is a warning; demiarch converge tries again.
desktop_vendor_install() {
  local name=$1 url=$2 home script rc=0
  shift 2
  [[ -n ${DEMIARCH_SKIP_PACKAGES:-} ]] && return 0
  home=$(config_home)
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would install $name with the vendor installer $url"; return 0; fi
  [[ -d $home ]] || return 0
  script=$(mktemp)
  if ! curl -fsSL --proto '=https' "$url" -o "$script"; then
    rm -f "$script"; warn "$name was not installed: could not download $url"; return 0
  fi
  chmod 644 "$script"
  # shellcheck disable=SC2016  # expanded by the inner bash
  desktop_as_user env PATH="$home/.local/bin:$PATH" bash -c 'cd "$HOME" && exec bash "$@"' bash "$script" "$@" </dev/null || rc=$?
  rm -f "$script"
  (( rc == 0 )) || warn "$name was not installed (the vendor installer exited with $rc); demiarch converge tries again"
  return 0
}

desktop_claude_code_setup() {
  [[ -x $(config_home)/.local/bin/claude ]] && return 0
  desktop_vendor_install "Claude Code" https://claude.ai/install.sh
}

desktop_grok_build_setup() {
  local home
  home=$(config_home)
  [[ -x $home/.local/bin/grok ]] && return 0
  if [[ ! -x $home/.grok/bin/grok ]]; then
    desktop_vendor_install "Grok Build" https://x.ai/cli/install.sh
  fi
  # Grok installs into ~/.grok/bin; make the command available beside the other user commands.
  if [[ -z ${DEMIARCH_DRY_RUN:-} && -z ${DEMIARCH_SKIP_PACKAGES:-} && -x $home/.grok/bin/grok && ! -e $home/.local/bin/grok && ! -L $home/.local/bin/grok ]]; then
    ensure_user_dir "$home/.local/bin"
    user_home_as_account "$home/.local/bin" ln -s "$home/.grok/bin/grok" "$home/.local/bin/grok"
  fi
  return 0
}

desktop_hermes_setup() {
  [[ -d $(config_home)/.hermes/hermes-agent ]] || \
    desktop_vendor_install "Hermes Agent" https://hermes-agent.nousresearch.com/install.sh \
      --non-interactive --skip-browser --no-gateway-service
  desktop_hermes_local_model
}

# desktop_ollama_gpu: cuda, rocm or cpu, from the detected GPUs. NVIDIA wins over AMD.
desktop_ollama_gpu() {
  hardware_ensure
  if [[ " ${HW_GPU_VENDORS:-} " == *" nvidia "* ]]; then echo cuda
  elif [[ " ${HW_GPU_VENDORS:-} " == *" amd "* ]]; then echo rocm
  else echo cpu; fi
}

desktop_ollama_setup() {
  local gpu pkg
  gpu=$(desktop_ollama_gpu)
  case $gpu in cuda) pkg=ollama-cuda ;; rocm) pkg=ollama-rocm ;; *) pkg='' ;; esac
  if [[ -n $pkg && -z ${DEMIARCH_SKIP_PACKAGES:-} ]]; then
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would install $pkg for the $gpu GPU"
    elif [[ -n $(missing "$pkg") ]]; then repo_install "$pkg" || warn "could not install $pkg; Ollama runs on the CPU"; fi
  fi
  desktop_hermes_local_model
}

# desktop_gpu_vram_mib: the largest VRAM size reported by a GPU, in MiB, or 0.
desktop_gpu_vram_mib() {
  local f v best=0 root
  root=$(hardware_root)
  for f in "$root"/sys/class/drm/card[0-9]*/device/mem_info_vram_total; do
    [[ -r $f ]] || continue
    v=$(< "$f")
    [[ $v =~ ^[0-9]+$ ]] || continue
    v=$(( v / 1048576 ))
    (( v > best )) && best=$v
  done
  # NVIDIA reports its memory through nvidia-smi rather than AMD's sysfs file.
  if [[ -z $root ]] && command -v nvidia-smi >/dev/null 2>&1; then
    while IFS= read -r v; do
      v=${v//[[:space:]]/}
      [[ $v =~ ^[0-9]+$ ]] || continue
      (( v > best )) && best=$v
    done < <(timeout 10 nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null || true)
  fi
  echo "$best"
}

# desktop_local_model: qwen3.5:9b (a 6.6 GB download) when the GPU can run it. Only a GPU
# that reports less than 8 GB gets the smaller qwen3.5:4b. When the size cannot be read (for
# example a driver not loaded in the chroot), use 9b unless there is no supported GPU.
desktop_local_model() {
  local vram gpu
  vram=$(desktop_gpu_vram_mib)
  gpu=$(desktop_ollama_gpu)
  if (( vram == 0 )); then
    if [[ $gpu == cpu ]]; then echo qwen3.5:4b; else echo qwen3.5:9b; fi
  elif (( vram >= 7500 )); then echo qwen3.5:9b
  elif [[ $gpu == cuda && -z $(hardware_root) ]] && ! { command -v nvidia-smi >/dev/null 2>&1 && timeout 10 nvidia-smi -L >/dev/null 2>&1; }; then
    # An integrated AMD GPU reports a little memory; the NVIDIA GPU may not be readable yet.
    echo qwen3.5:9b
  else echo qwen3.5:4b; fi
}

# desktop_hermes_point_model CONFIG: point Hermes Agent at the local model. The vendor installer
# seeds config.yaml with an empty model section, so fill that section in. Keep a model the
# account already chose.
desktop_hermes_point_model() {
  local cfg=$1 result
  if [[ -f $cfg ]]; then
    result=$(awk '
      function clean(s) {
        sub(/^[^:]*:[[:space:]]*/, "", s)
        sub(/[[:space:]]+#.*$/, "", s)
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", s)
        gsub(/^["\047]|["\047]$/, "", s)
        return s
      }
      function settings() {
        print "model:"
        print "  default: demiarch-local"
        print "  provider: custom"
        print "  base_url: http://127.0.0.1:11434/v1"
        print "  ollama_num_ctx: 65536"
        print "  context_length: 65536"
      }
      { lines[++n]=$0 }
      /^model:/ { inside=1; next }
      /^[^[:space:]#]/ { inside=0 }
      inside && /^[[:space:]]+(default|model|provider):/ {
        value=clean($0)
        if (value != "" && value != "auto" && value != "null") custom=1
      }
      END {
        if (custom) { for(i=1;i<=n;i++) print lines[i]; exit }
        inside=0; written=0
        for(i=1;i<=n;i++) {
          line=lines[i]
          if (line ~ /^model:/) { settings(); written=1; inside=1; continue }
          if (line ~ /^[^[:space:]#]/) inside=0
          if (inside && line ~ /^[[:space:]]+(default|model|provider|base_url|ollama_num_ctx|context_length):/) continue
          print line
        }
        if (!written) settings()
      }' "$cfg")
  else
    result=$'model:\n  default: demiarch-local\n  provider: custom\n  base_url: http://127.0.0.1:11434/v1\n  ollama_num_ctx: 65536\n  context_length: 65536'
  fi
  printf '%s\n' "$result" | user_home_write "$cfg"
}

# desktop_hermes_local_model: when Ollama and Hermes Agent are both chosen, pull a model sized
# to the VRAM, give it a 64K context, and point Hermes at it. Runs from both modules' setup,
# and does the work once.
desktop_hermes_local_model() {
  desktop_app_chosen ollama && desktop_app_chosen hermes || return 0
  [[ -n ${DEMIARCH_SKIP_PACKAGES:-} ]] && return 0
  local home model marker started=0 ok=1 i
  home=$(config_home)
  marker=$home/.local/state/demiarch/hermes-local-model
  [[ -f $marker ]] && return 0
  model=$(desktop_local_model)
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would pull $model for Ollama, give it a 64K context, and point Hermes Agent at it"
    return 0
  fi
  [[ -d $home/.hermes/hermes-agent ]] || return 0
  command -v ollama >/dev/null || { warn "Ollama is not installed, so Hermes Agent has no local model yet"; return 0; }
  if ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    if [[ $EUID -eq 0 ]] && id ollama >/dev/null 2>&1; then
      # Use the same model store as Arch's ollama.service, also inside the install chroot.
      install -d -o ollama -g ollama -m 755 /var/lib/ollama
      runuser -u ollama -- env HOME=/var/lib/ollama OLLAMA_MODELS=/var/lib/ollama OLLAMA_HOST=127.0.0.1:11434 ollama serve >/dev/null 2>&1 &
    else
      ollama serve >/dev/null 2>&1 &
    fi
    started=$!
    for i in $(seq 1 30); do curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && break; sleep 1; done
  fi
  if desktop_as_user ollama pull "$model" >/dev/null 2>&1; then
    user_home_as_account "$home/.local/state" mkdir -p "$home/.local/state/demiarch"
    printf 'FROM %s\nPARAMETER num_ctx 65536\n' "$model" | user_home_write "$home/.local/state/demiarch/Modelfile"
    desktop_as_user ollama create demiarch-local -f "$home/.local/state/demiarch/Modelfile" >/dev/null 2>&1 || ok=0
  else
    ok=0
  fi
  if (( started )); then kill "$started" 2>/dev/null || true; wait "$started" 2>/dev/null || true; fi
  (( ok )) || { warn "could not prepare the local model for Hermes Agent; demiarch converge tries again"; return 0; }
  local cfg=$home/.hermes/config.yaml
  user_home_as_account "$home/.hermes" mkdir -p "$home/.hermes"
  desktop_hermes_point_model "$cfg"
  printf '%s\n' "$model" | user_home_write "$marker"
  echo "Hermes Agent uses the local model $model with a 64K context"
}

# desktop_write_app_choices: save which browser, terminal and file manager the key bindings
# follow, in ~/.local/state/demiarch/app-choices. Written only when a choice differs from the
# defaults, so a default install keeps no such file and behaves as before.
desktop_write_app_choices() {
  local home browser terminal files dst text=''
  home=$(config_home)
  dst=$home/.local/state/demiarch/app-choices
  browser=$(desktop_category_pick browsers brave-origin chrome firefox || true)
  terminal=$(desktop_category_pick terminals ghostty kitty || true)
  files=$(desktop_category_pick files nautilus thunar || true)
  [[ -z $browser || $browser == brave-origin ]] || text+="browser=$browser"$'\n'
  [[ -z $terminal || $terminal == ghostty ]] || text+="terminal=$terminal"$'\n'
  [[ -z $files || $files == nautilus ]] || text+="files=$files"$'\n'
  # Nothing chosen in a category: the key opens the app launcher instead of a missing app.
  [[ -n $browser ]] || text+=$'browser=none\n'
  [[ -n $terminal ]] || text+=$'terminal=none\n'
  [[ -n $files ]] || text+=$'files=none\n'
  if [[ -z $text ]]; then
    if [[ -f $dst && -z ${DEMIARCH_DRY_RUN:-} ]]; then
      user_home_guard "$dst" parents
      if [[ ${DEMIARCH_KEPT_HOME:-} == 1 ]]; then
        managed_backup "$dst" || die "could not back up $dst"
      else
        user_home_as_account "$dst" rm -f "$dst"
      fi
      desktop_reload_app_choices
    fi
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then printf 'would follow these app choices:\n%s' "$text"; return 0; fi
  [[ -d $home ]] || return 0
  user_home_as_account "$home/.local/state" mkdir -p "$home/.local/state/demiarch"
  local changed=1
  if [[ -f $dst ]] && printf '%s' "$text" | cmp -s - "$dst"; then changed=0; fi
  printf '%s' "$text" | user_home_write "$dst"
  if (( changed )); then desktop_reload_app_choices; fi
  return 0
}

# desktop_reload_app_choices: key bindings read the saved app choices when Hyprland loads its
# config, so reload a live session after the file changes (#643). Skipped for dry runs, when
# DEMIARCH_DESTDIR points at another root, and outside Hyprland. A failed reload is not an error.
desktop_reload_app_choices() {
  [[ -z ${DEMIARCH_DRY_RUN:-} && -z ${DEMIARCH_DESTDIR:-} ]] || return 0
  [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] && command -v hyprctl >/dev/null 2>&1 || return 0
  hyprctl reload >/dev/null 2>&1 || true
  return 0
}

# desktop_apply_app_defaults: the default browser and file manager follow the choice when the
# default app of that category was left out.
desktop_apply_app_defaults() {
  [[ -z ${DEMIARCH_DRY_RUN:-} ]] || return 0
  command -v xdg-mime >/dev/null || return 0
  local browser files unit current desk
  browser=$(desktop_category_pick browsers brave-origin chrome firefox || true)
  if [[ -n $browser && $browser != brave-origin ]]; then
    current=$(desktop_as_user xdg-mime query default x-scheme-handler/https 2>/dev/null || true)
    if [[ -z $current || $current == brave-origin.desktop || $current == firefox.desktop ]]; then
      desk=firefox.desktop
      [[ $browser == chrome ]] && desk=google-chrome.desktop
      for unit in x-scheme-handler/http x-scheme-handler/https text/html application/xhtml+xml; do
        desktop_as_user xdg-mime default "$desk" "$unit" || true
      done
    fi
  fi
  files=$(desktop_category_pick files nautilus thunar || true)
  if [[ $files == thunar ]]; then
    current=$(desktop_as_user xdg-mime query default inode/directory 2>/dev/null || true)
    if [[ -z $current || $current == org.gnome.Nautilus.desktop ]]; then
      desktop_as_user xdg-mime default thunar.desktop inode/directory || true
    fi
  fi
  return 0
}

# desktop_finish_app_choices: after the desktop modules, save the apps the key bindings open
# and set the default browser and file manager. Old installs without these choices are left alone.
desktop_finish_app_choices() {
  [[ -z ${DEMIARCH_SKIP_CONFIGS:-} ]] || return 0
  desktop_has_app_choices || return 0
  desktop_write_app_choices
  local home marker
  home=$(config_home)
  marker=$home/.local/state/demiarch/app-defaults
  # Set defaults once, so a later choice made in the desktop itself stays.
  if [[ -z ${DEMIARCH_DRY_RUN:-} && -d $home && ! -f $marker && -f $home/.local/state/demiarch/app-choices ]]; then
    desktop_apply_app_defaults
    printf '1\n' | user_home_write "$marker"
  fi
  return 0
}

# shellcheck source=core/lib/assistant.sh
source "$DEMIARCH_ROOT/lib/assistant.sh"
