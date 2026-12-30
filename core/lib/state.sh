# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# What this machine was installed as, so demiarch update and demiarch converge know what to
# bring up to date. Source after common.sh:
#   source "$DEMIARCH_ROOT/lib/state.sh"
#
# The installer writes /etc/demiarch/state.conf, plain KEY="value" lines:
#
#   DEMIARCH_PROFILE="floating"        the desktop: floating, tiling or none ("standard", the old
#                                      name of floating, is read as floating)
#   DEMIARCH_USER="alex"               the account that receives the desktop config
#   DEMIARCH_SKIP_APPS="nautilus"        default apps turned off (brave-origin grok-bot nautilus btop nvim
#                                      spotify vesktop steam); a new install that chose nothing
#                                      records grok-bot spotify vesktop steam, and a missing
#                                      line (an older install) means none
#   DEMIARCH_EXTRA_APPS="firefox kitty"   additional apps chosen in the installer; a missing
#                                      line means none
#   DEMIARCH_REPO_URL="https://github.com/berition/demiArch"
#   DEMIARCH_REF="main"                the branch or tag demiarch update follows
#   DEMIARCH_CHANNEL="main"            the update channel: main (latest stable release, the
#                                      default) or staging; see "The update channel" below
#   DEMIARCH_VERSION="0.1.6"           the toolbox version now in place
#   DEMIARCH_RELEASE="v0.1.6"          the release it came from, when known
#   DEMIARCH_COMMIT="<sha>"            the commit it came from, when known
#   DEMIARCH_INSTALLED="2026-12-03T21:00:00-08:00"
#   DEMIARCH_UPDATED="..."             the last demiarch update
#   DEMIARCH_SNAPSHOT="2026-12-22"     the Arch Linux Archive snapshot date on this machine
#   DEMIARCH_MIRRORS="snapshot"      "snapshot" (pinned ALA) or "live" (rolling mirrors)
#
# Machines installed before this file existed have none. Then the profile and the account are
# worked out from the links in the account's ~/.config/hypr, and converge writes the file the
# first time it runs for real.
#
# DEMIARCH_DESTDIR puts every system file demiArch manages under another directory. The tests
# use it; on a real machine it is empty.
# ──────────────────────────────────────────────────────────────────────────────────────────────

DEMIARCH_DEFAULT_REPO_URL=https://github.com/berition/demiArch
DEMIARCH_DEFAULT_REF=main
: "${DEMIARCH_DESTDIR:=}"

# The toolbox on an installed system, and the parts of core/ that go into it. tests/ stays in
# the repo.
DEMIARCH_TOOLBOX_DIR=${DEMIARCH_TOOLBOX_DIR:-/usr/local/lib/demiarch}
DEMIARCH_TOOLBOX_PARTS="VERSION CODENAME SNAPSHOT bin lib tools packages desktops converge.d"

state_file() {
  printf '%s' "${DEMIARCH_STATE_FILE:-$DEMIARCH_DESTDIR/etc/demiarch/state.conf}"
}

# state_get KEY: one value from the state file. Empty, and false, when it is not there. Read
# as text, never sourced.
state_get() {
  local file line value
  file=$(state_file)
  [[ -f $file ]] || return 1
  line=$(grep -m 1 -E "^$1=" "$file" || true)
  [[ -n $line ]] || return 1
  value=${line#*=}
  if [[ $value == \"*\" ]]; then value=${value#\"}; value=${value%\"}; fi
  printf '%s' "$value"
}

# state_text KEY=VALUE...: the whole file, with a header.
state_text() {
  local pair
  echo '# Written by demiArch. demiarch update and demiarch converge read this to know what'
  echo '# this machine is. Change DEMIARCH_PROFILE or DEMIARCH_REF here, or pass --profile and'
  echo '# --ref, to switch.'
  for pair in "$@"; do
    [[ $pair == *=* ]] || continue
    printf '%s="%s"\n' "${pair%%=*}" "${pair#*=}"
  done
}

# state_set KEY=VALUE...: change some keys and keep the rest. Written to a temporary file
# and renamed, so a cut-off run never leaves half a file.
state_set() {
  local file key pair line tmp
  local -a keys=() pairs=()
  file=$(state_file)
  for pair in "$@"; do keys+=("${pair%%=*}"); done
  if [[ -f $file ]]; then
    while IFS= read -r line; do
      [[ $line =~ ^([A-Z_][A-Z0-9_]*)= ]] || continue
      key=${BASH_REMATCH[1]}
      [[ " ${keys[*]} " == *" $key "* ]] && continue
      line=${line#*=}
      if [[ $line == \"*\" ]]; then line=${line#\"}; line=${line%\"}; fi
      pairs+=("$key=$line")
    done < "$file"
  fi
  pairs+=("$@")
  install -d -m 755 "$(dirname "$file")"
  tmp=$(mktemp "$file.XXXXXX")
  state_text "${pairs[@]}" > "$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$file"
}

# state_home_of USER: the account's home, or nothing.
state_home_of() { getent passwd "$1" 2>/dev/null | cut -d: -f6; }

# state_profile_from_home HOME: floating or tiling, read from where ~/.config/hypr/mode.lua
# points. Nothing when there is no demiArch desktop there.
state_profile_from_home() {
  local target
  target=$(readlink "$1/.config/hypr/mode.lua" 2>/dev/null) || return 1
  case $target in
    */desktops/floating/*|*/desktops/standard/*) printf 'floating' ;;
    */desktops/tiling/*|*/desktops/native/*) printf 'tiling' ;;
    *) return 1 ;;
  esac
}

# state_detect_user: the first normal account (uid 1000 and up) whose Hyprland config points
# into the toolbox, else the first normal account that has a home folder.
state_detect_user() {
  local name uid home first=''
  while IFS=: read -r name _ uid _ _ home _; do
    (( uid >= 1000 && uid < 60000 )) || continue
    [[ -d $home ]] || continue
    [[ -n $first ]] || first=$name
    if state_profile_from_home "$home" >/dev/null; then printf '%s' "$name"; return 0; fi
  done < <(getent passwd 2>/dev/null)
  [[ -n $first ]] || return 1
  printf '%s' "$first"
}

# state_detect_profile USER: from that account's links, else floating when the demiArch
# Hyprland session is installed, else none.
state_detect_profile() {
  local home
  home=$(state_home_of "${1:-}")
  if [[ -n $home ]] && state_profile_from_home "$home"; then return 0; fi
  if [[ -f $DEMIARCH_DESTDIR/usr/share/wayland-sessions/demiarch-hyprland.desktop ]]; then
    printf 'floating'
  else
    printf 'none'
  fi
}

# state_repo_url_is_legacy URL: true when URL is the repository from before the GitHub rename,
# github.com/PSYberition/demiArch, in any letter case, with or without a scheme, a .git suffix
# or a trailing slash.
state_repo_url_is_legacy() {
  local url=${1,,}
  url=${url%/}
  url=${url%.git}
  url=${url%/}
  url=${url/#git@github.com:/github.com/}
  url=${url#ssh://git@}
  url=${url#git://}
  url=${url#https://}
  url=${url#http://}
  url=${url#www.}
  [[ $url == github.com/psyberition/demiarch ]]
}

# state_migrate_repo_url: installs from before the rename saved the old repository URL in
# state.conf. Rewrite it to the current one; any other URL (a fork, a local path) is kept.
# Prints the old URL when it rewrote it. A dry run changes nothing.
state_migrate_repo_url() {
  local saved
  saved=$(state_get DEMIARCH_REPO_URL) || return 1
  state_repo_url_is_legacy "$saved" || return 1
  [[ -n ${DEMIARCH_DRY_RUN:-} && ${DEMIARCH_DRY_RUN:-} != 0 ]] || \
    state_set "DEMIARCH_REPO_URL=$DEMIARCH_DEFAULT_REPO_URL"
  printf '%s' "$saved"
}

# state_repo_url / state_ref: what demiarch update follows.
state_repo_url() { state_get DEMIARCH_REPO_URL || printf '%s' "$DEMIARCH_DEFAULT_REPO_URL"; }
state_ref()      { state_get DEMIARCH_REF || printf '%s' "$DEMIARCH_DEFAULT_REF"; }

# The update channel (demiArch #42): a named release channel saved as DEMIARCH_CHANNEL in
# state.conf, so later channels (beta, nightly) are only new names, not a new setting.
#
#   main      the default: demiarch update follows the latest stable GitHub release, as before
#             ("stable" is accepted as another name for main)
#   staging   the staging branch
#   NAME      any other channel follows the branch (or tag) of that name
#
# Without DEMIARCH_CHANNEL the old rule holds: a saved DEMIARCH_REF other than main is
# followed. Once a channel is saved, it decides instead of the saved DEMIARCH_REF. --ref and
# the DEMIARCH_REF environment variable still override it for that run.
# shellcheck disable=SC2034  # used by tools/channel
DEMIARCH_CHANNELS="main staging"

# channel_name NAME: the channel NAME means, as saved: lower case, "stable" becomes main.
channel_name() {
  local name=${1,,}
  [[ $name == stable ]] && name=main
  printf '%s' "$name"
}

# channel_valid NAME: a plain channel name (letters, digits, dot, dash, underscore).
channel_valid() { [[ $1 =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; }

# state_channel: the saved update channel, main when none is saved.
state_channel() {
  local name
  name=$(state_get DEMIARCH_CHANNEL || true)
  name=$(channel_name "$name")
  [[ -n $name ]] && channel_valid "$name" || name=main
  printf '%s' "$name"
}

# toolbox_copy CORE DEST: copy the toolbox parts of a core/ directory into DEST, owned by
# root when this runs as root, and writable only by root.
toolbox_copy() {
  local core=$1 dest=$2 part repo
  install -d -m 755 "$dest"
  for part in $DEMIARCH_TOOLBOX_PARTS; do
    [[ -e $core/$part ]] || continue
    cp -a "$core/$part" "$dest/"
  done
  # docs/ and README live beside core/ in the repo, and the assistant reads them offline (#610).
  repo=$(dirname "$core")
  if [[ -d $repo/docs ]]; then
    rm -rf "$dest/docs"
    cp -a "$repo/docs" "$dest/docs"
  fi
  if [[ -f $repo/README.md ]]; then
    cp -a "$repo/README.md" "$dest/README.md"
  fi
  if [[ $EUID -eq 0 ]]; then chown -R root:root "$dest"; fi
  chmod -R go-w "$dest"
}
