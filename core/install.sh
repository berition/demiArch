#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch base installer. Run from the official Arch ISO as root, from a copy of the repo:
#
#   bash core/install.sh             install
#   bash core/install.sh --dry-run   read this computer, print the whole plan, change nothing
#
# The install.sh at the repo root is a small bootstrap for curl | bash. It downloads a pinned
# release of this repo and runs this file from it, passing its options through.
#
# Follows the Arch Wiki Installation guide, in order, for a UEFI machine:
# one or more whole disks joined into a single btrfs volume with snapshot-ready subvolumes,
# a 1 GiB EFI system partition at /boot on the first disk, zram swap, Limine bootloader.
# Processor microcode and graphics drivers are chosen from detected hardware (core/lib/
# hardware.sh), and what was detected is saved in the new system as /etc/demiarch/hardware.conf.
#
# WARNING: this always erases every disk you pick, completely. demiArch never keeps or reuses
# old partitions and never installs next to another system, so back up anything you want to
# keep first. It refuses to run anywhere but the Arch ISO.
#
# It is not safe to run again on a finished install. If it stops partway, running it again
# starts over from the beginning and, after a new "erase" confirmation, wipes the disks again.
#
# Run it with no options on a screen and it opens a guided, full-screen installer: plain-language
# pages with a step bar, a Wi-Fi picker, a drive picker with an erase warning, and a review page.
# Everything it prints is also saved in /tmp/demiarch-install.log. Options:
#   -n, --dry-run     read this computer, print the whole plan, change nothing
#       --advanced    preview an Advanced disk layout in free space (requires --dry-run)
#       --plan FILE   disk plan for --advanced; see docs/install-terminal.md
#   -p, --plain       no full-screen pages: ask the questions one line at a time
#       --no-tui      the same as --plain
#   -y, --yes         never ask for the final "type erase" and use the plain questions; for
#                     unattended installs together with the variables below
#       --channel NAME
#                     update channel the installed system follows: main (default) or staging
#                     ("stable" means main); same as DEMIARCH_CHANNEL
#   -h, --help        this text
# The plain questions are also used when there is no terminal (a script, a virtual machine
# without a console) or when every answer is already preset. For unattended
# installs every answer can be preset with a variable, for example:
#   DEMIARCH_DISKS="/dev/nvme0n1 /dev/nvme1n1" DEMIARCH_HOSTNAME=pc DEMIARCH_USER=me \
#   DEMIARCH_PASSWORD=secret DEMIARCH_YES=yes bash core/install.sh
#
# DEMIARCH_DISKS    space separated; the first disk also holds the boot partition
# DEMIARCH_YES      yes skips the final "type erase" confirmation (this one wipes disks, so
#                   it is separate from the package tools' DEMIARCH_ASSUME_YES)
# DEMIARCH_LAYOUT   how several disks are joined (ignored for one disk):
#                     single  all space usable, no redundancy (default)
#                     raid0   all space usable, striped for speed, no redundancy
#                     raid1   mirrored, half the space usable, survives one dead disk
# DEMIARCH_PROFILE  hyprland (or floating) installs the demiArch Hyprland desktop, starting in
#                   Floating (the default a real install offers). tiling starts that desktop in
#                   Tiling (native is its old name). minimal (or none) stops after the base
#                   system, which boots to a text login. A dry run uses floating when this is
#                   unset, and says so.
# DEMIARCH_SKIP_APPS
#                   default apps to leave out, by module name: brave-origin, grok-bot, nautilus,
#                   btop, nvim, spotify, vesktop, steam, ghostty
#                   (words or commas). When it is not set, a new install leaves out grok-bot,
#                   spotify, vesktop and steam, and installs brave-origin, nautilus, btop and
#                   nvim. Set it empty (DEMIARCH_SKIP_APPS=) to install every one of them.
#                   The guided pages ask this on the "apps" page. Kept in state.conf, so
#                   demiarch update does not bring them back.
# DEMIARCH_EXTRA_APPS
#                   additional apps to install, by module name (words or commas): chrome,
#                   firefox, micro, vscodium, kitty, thunar, discord, signal, telegram, heroic,
#                   mpv, vlc, gimp, krita, obs, libreoffice, claude, claude-code, grok-build,
#                   hermes, ollama. When it is not set, no additional apps are installed.
#                   Kept in state.conf, so demiarch update keeps these apps.
# DEMIARCH_LOCAL_ASSISTANT
#                   yes installs the optional local AI assistant. When it is not set, a new
#                   install turns it on only on a computer that can reasonably run it
#                   (x86_64, 16 GB RAM, a GPU with at least 6 GB of memory, and 15 GB free).
#                   no leaves it off. Not offered for a minimal install. Kept in state.conf.
#                   The model itself is downloaded the first time the assistant is opened.
# DEMIARCH_LIB32_DRIVERS
#                   no leaves out the 32-bit graphics drivers and the multilib repository,
#                   which are installed by default. LIB32_DRIVERS=no in local.conf does the
#                   same, and DEMIARCH_LOCAL_CONF names a local.conf that is also copied into
#                   the new system as /etc/demiarch/local.conf.
# DEMIARCH_CHANNEL  update channel saved in /etc/demiarch/state.conf for demiarch update:
#                   main (default, latest stable release) or staging (the staging branch).
#                   "stable" means main.
# DEMIARCH_DRY_RUN  1 is the same as --dry-run. A dry run stops before the erase confirmation,
#                   so it never touches a disk. It is the only mode that runs outside the ISO,
#                   and the only one that accepts DEMIARCH_SYSROOT (a test machine's /sys tree).
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────────── helpers ──
# While the guided pages are on screen (WIZ_ACTIVE=1) nothing may be printed over them, so
# messages go to the log file instead. Once the install runs, log also moves the progress page on.
LAST_ERROR=''
log() {
  if [[ -n ${WIZ_STATE_FILE:-} ]]; then
    wiz_stage_set "$*"
    printf '\n==> %s\n' "$*"
  elif (( ${WIZ_ACTIVE:-0} )); then
    printf '\n==> %s\n' "$*" >> "$WIZ_LOG"
  else
    printf '\n\033[1;34m==>\033[0m \033[1m%s\033[0m\n' "$*"
  fi
}
warn() {
  if (( ${WIZ_ACTIVE:-0} )); then printf 'warning: %s\n' "$*" >> "$WIZ_LOG"
  else printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; fi
}
die() {
  LAST_ERROR=$*
  if (( ${WIZ_ACTIVE:-0} )); then printf 'error: %s\n' "$*" >> "$WIZ_LOG"
  else printf '\n\033[1;31merror:\033[0m %s\n' "$*" >&2; fi
  exit 1
}

# Until the user confirms, nothing on any drive is touched. Say so when something goes wrong,
# so nobody panics, and say the opposite once drives have been changed.
CHANGED=0
# Temporary files for pacstrap: a copy of pacman.conf, and the hook directory that holds
# back the mkinitcpio hook. Removed when the install ends, also on an error.
PACSTRAP_TMP=""
install_speedup_cleanup() {
  [[ -z ${PACSTRAP_TMP:-} ]] || rm -rf -- "$PACSTRAP_TMP"
  PACSTRAP_TMP=""
}

on_exit() {
  local exit_code=$?
  install_speedup_cleanup
  if (( ${WIZ_ACTIVE:-0} )); then
    (( exit_code == 0 )) && { wiz_leave; return 0; }
    wiz_failed "$exit_code" "$CHANGED" "$LAST_ERROR"
    return 0
  fi
  (( exit_code == 0 )) && return 0
  if (( CHANGED )); then
    printf '\n\033[1;31mThe install stopped partway.\033[0m' >&2
    printf ' Your drives are half installed.\n' >&2
    printf 'Fix the problem shown above and run this script again to start over.\n' >&2
  else
    printf '\nNothing on your drives was changed.\n' >&2
  fi
}
trap on_exit EXIT

INSTALL_ARGS=("$@")
# Advanced mode is separate and always exits here; it never falls back to the default installer.
advanced_seen='' advanced_plan_seen='' advanced_skip=''
for advanced_arg in "$@"; do
  if [[ -n $advanced_skip ]]; then advanced_skip=''; continue; fi
  case $advanced_arg in
    --channel) advanced_skip=1 ;;
    --advanced) advanced_seen=1 ;;
    --plan|--plan=*) advanced_plan_seen=1 ;;
  esac
done
if [[ -n $advanced_seen ]]; then
  advanced_library=$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" && pwd)/lib/advanced-disks.sh
  [[ -r $advanced_library ]] || die "$advanced_library is missing. Run core/install.sh from a full copy of the demiArch repo"
  # shellcheck source=core/lib/advanced-disks.sh
  source "$advanced_library"
  # Advanced mode prints its own failure summary, including what it changed.
  # Call it directly so that set -e remains active inside the Advanced installer.
  trap - EXIT
  advanced_disk_main "$@"
  exit $?
fi
if [[ -n $advanced_plan_seen ]]; then
  die "--plan requires --advanced"
fi
unset advanced_seen advanced_plan_seen advanced_skip advanced_arg

CHANNEL_FLAG_GIVEN=''
DRY_RUN=${DEMIARCH_DRY_RUN:-}
[[ $DRY_RUN == 0 ]] && DRY_RUN=''
NO_TUI=${DEMIARCH_PLAIN:-}
[[ $NO_TUI == 0 ]] && NO_TUI=''
while (( $# )); do
  case $1 in
    -n|--dry-run) DRY_RUN=1 ;;
    -p|--plain|--no-tui) NO_TUI=1 ;;
    -y|--yes)     DEMIARCH_YES=yes; NO_TUI=1 ;;
    --channel)    (( $# >= 2 )) && [[ -n $2 ]] || die "--channel needs a name (for example main or staging)"
                  DEMIARCH_CHANNEL=$2; CHANNEL_FLAG_GIVEN=1; shift ;;
    --channel=*)  DEMIARCH_CHANNEL=${1#--channel=}
                  [[ -n $DEMIARCH_CHANNEL ]] || die "--channel needs a name (for example main or staging)"
                  CHANNEL_FLAG_GIVEN=1 ;;
    -h|--help)    awk '/^# ─/ { n++; next } n == 1 { sub(/^# ?/, ""); print } n > 1 { exit }' \
                    "${BASH_SOURCE[0]}"; exit 0 ;;
    *)            die "unknown option $1 (try --help)" ;;
  esac
  shift
done

# This wipes disks, so it must never run on an installed system. The Arch ISO has /run/archiso.
# A dry run stops before anything is changed, so it may run anywhere.
if [[ ! -d /run/archiso ]]; then
  [[ -n $DRY_RUN ]] \
    || die "this only runs from the Arch ISO. This is an installed system, so nothing was \
touched."
  warn "dry run outside the Arch ISO: a real install would refuse to start here"
fi
# A fake /sys tree is for tests. Installing from it would pick disks by the wrong names.
[[ -z ${DEMIARCH_SYSROOT:-} || -n $DRY_RUN ]] \
  || die "DEMIARCH_SYSROOT is only for dry runs; unset it to install"

# Hardware detection is shared with the demiArch toolbox, so this needs the rest of the repo.
# This file lives in core/, so the repo is one level up.
REPOSITORY_DIRECTORY=$(cd "$(dirname "${BASH_SOURCE[0]:-.}")/.." && pwd)
HARDWARE_LIBRARY=$REPOSITORY_DIRECTORY/core/lib/hardware.sh
[[ -r $HARDWARE_LIBRARY ]] || die "$HARDWARE_LIBRARY is missing. Run core/install.sh from a \
full copy of the demiArch repo, or use the install.sh bootstrap at the repo root."
# shellcheck source=core/lib/hardware.sh
source "$HARDWARE_LIBRARY"
# The pacman helpers, for switching on multilib. They use the die and warn defined above.
DEMIARCH_ROOT=$REPOSITORY_DIRECTORY/core
# shellcheck source=core/lib/packages.sh
source "$DEMIARCH_ROOT/lib/packages.sh"
# shellcheck source=core/lib/state.sh
source "$DEMIARCH_ROOT/lib/state.sh"
# shellcheck source=core/lib/wizard.sh
source "$DEMIARCH_ROOT/lib/wizard.sh"
# shellcheck source=core/lib/integrity.sh
source "$DEMIARCH_ROOT/lib/integrity.sh"
INSTALL_CHANNEL=''
if [[ -n ${DEMIARCH_CHANNEL:-} ]]; then
  INSTALL_CHANNEL=$(channel_name "$DEMIARCH_CHANNEL")
  channel_valid "$INSTALL_CHANNEL" \
    || die "DEMIARCH_CHANNEL: $DEMIARCH_CHANNEL is not a valid channel name (use main or staging)"
elif [[ -z ${DEMIARCH_REF:-} || ${DEMIARCH_REF:-} == main ]]; then
  INSTALL_CHANNEL=main
fi
# ───────────────────────────────────────────────────────────── channel and version (#200) ──
# The guided installer asks which channel or version to install, unless it was already chosen
# with --channel, --version or --choose (the bootstrap then sets DEMIARCH_CHANNEL_CHOSEN=1),
# or this installer was started by that page after switching to the chosen ref.
# When the choice is not what this copy is, the chosen branch or release tag is downloaded and
# its core/install.sh takes over, with the choice marked as made so it is not asked again.

# install_pinned_release: the stable release the bootstrap at the repo root pins, or empty.
install_pinned_release() {
  local file=$REPOSITORY_DIRECTORY/install.sh
  [[ -r $file ]] || return 0
  sed -n 's/^[[:space:]]*local -r release_tag=\([^[:space:]]*\).*/\1/p' "$file" | head -n1
}

# install_pinned_sha256: the SHA-256 the bootstrap pins for that release, or empty.
install_pinned_sha256() {
  local file=$REPOSITORY_DIRECTORY/install.sh
  [[ -r $file ]] || return 0
  awk '/local -r pinned_tarball_sha256=/ { getline; gsub(/[^0-9a-fA-F]/, ""); print; exit }' "$file"
}

# install_running_source: what this copy of the installer is, as "tag:TAG", "branch:NAME" or
# "current" (a checkout, or a copy the bootstrap did not describe).
install_running_source() {
  if [[ -n ${DEMIARCH_RELEASE:-} ]]; then
    printf 'tag:%s' "$DEMIARCH_RELEASE"
  elif [[ -n $INSTALL_CHANNEL && $INSTALL_CHANNEL != main ]]; then
    printf 'branch:%s' "$INSTALL_CHANNEL"
  else
    printf 'current'
  fi
}

# install_choice_source CHANNEL RELEASE: the source a choice installs from. Stable (main with
# no release tag) is the pinned release, as the bootstrap downloads it.
install_choice_source() {
  local channel=$1 release=$2 pinned
  if [[ -n $release ]]; then
    printf 'tag:%s' "$release"
  elif [[ $channel != main ]]; then
    printf 'branch:%s' "$channel"
  else
    pinned=$(install_pinned_release)
    if [[ -n $pinned ]]; then printf 'tag:%s' "$pinned"; else printf 'branch:main'; fi
  fi
}

# install_choice_matches SOURCE RUNNING: true when SOURCE is what is already running.
install_choice_matches() {
  local source=$1 running=$2 pinned
  [[ $source == "$running" ]] && return 0
  # Without a release or channel from the bootstrap, this copy is taken as it is: choosing
  # stable keeps it.
  pinned=$(install_pinned_release)
  if [[ $running == current && -n $pinned && $source == "tag:$pinned" ]]; then
    return 0
  fi
  return 1
}

# install_fetch_source SOURCE DEST: download and unpack SOURCE into DEST/demiarch.
# Prints the reason and returns 1 on failure.
install_fetch_source() {
  local source=$1 dest=$2 repo url expected='' kind=${1%%:*} name=${1#*:}
  repo=${DEMIARCH_REPO_URL:-https://github.com/berition/demiArch}
  repo=${repo%/}
  if [[ $kind == tag ]]; then url=$repo/archive/refs/tags/$name.tar.gz
  else url=$repo/archive/refs/heads/$name.tar.gz; fi
  curl -fsSL --proto '=https,file' --retry 3 -o "$dest/demiarch.tar.gz" "$url" || {
    printf 'could not download %s' "$url"; return 1; }
  # Release tarballs are verified (#381): the pin in install.sh for the pinned release, the
  # checksum file published with the release for any other release tag. A branch has no
  # published checksum and needs --allow-unverified or DEMIARCH_ALLOW_UNVERIFIED=1.
  local fetch_rc=0 check_rc=0
  expected=${DEMIARCH_TARBALL_SHA256:-}
  if [[ -z $expected && $kind == tag ]]; then
    if [[ $name == "$(install_pinned_release)" ]]; then
      expected=$(install_pinned_sha256)
      [[ -n $expected ]] || { printf 'no checksum is pinned for %s' "$name"; return 1; }
    elif integrity_is_release_tag "$name"; then
      expected=$(integrity_fetch_release_sha256 "$repo" "$name") || fetch_rc=$?
      (( fetch_rc != 1 )) || { printf 'could not download the checksum published with %s' "$name"; return 1; }
      (( fetch_rc != 2 )) || { printf 'the checksum published with %s is not a valid SHA-256' "$name"; return 1; }
    fi
  fi
  if [[ -n $expected ]]; then
    integrity_check_file "$dest/demiarch.tar.gz" "$expected" || check_rc=$?
    (( check_rc != 2 )) || { printf 'the expected checksum for %s is not a valid SHA-256' "$url"; return 1; }
    (( check_rc == 0 )) || { printf 'checksum mismatch for %s' "$url"; return 1; }
  elif ! integrity_unverified_allowed; then
    printf '%s has no published checksum, so it cannot be verified (opt in with DEMIARCH_ALLOW_UNVERIFIED=1)' "${source#*:}"
    return 1
  fi
  mkdir -p "$dest/demiarch"
  tar -xzf "$dest/demiarch.tar.gz" -C "$dest/demiarch" --strip-components=1 || {
    printf 'could not unpack %s' "$url"; return 1; }
  [[ -r $dest/demiarch/core/install.sh ]] || {
    printf '%s does not contain core/install.sh' "$url"; return 1; }
}

# install_switch_source SOURCE CHANNEL RELEASE: hand over to SOURCE's installer. The choice
# travels in the environment (DEMIARCH_CHANNEL, DEMIARCH_RELEASE, DEMIARCH_CHANNEL_CHOSEN),
# never as a new option, so an older release that does not know this page still installs it.
install_switch_source() {
  local source=$1 channel=$2 release=$3 work reason=''
  work=$(mktemp -d "${TMPDIR:-/tmp}/demiarch-switch.XXXXXX")
  if (( WIZ_ACTIVE )); then wiz_leave; fi
  printf '\n\033[1;34m==>\033[0m Switching the installer to %s\n' "${source#*:}"
  if ! reason=$(install_fetch_source "$source" "$work"); then
    printf '\033[1;31merror:\033[0m %s. Nothing on your drives was changed.\n' "$reason" >&2
    rm -rf "$work"
    exit 1
  fi
  export DEMIARCH_CHANNEL=$channel
  export DEMIARCH_CHANNEL_CHOSEN=1
  if [[ -n $release ]]; then
    export DEMIARCH_RELEASE=$release
  elif [[ $channel == main ]]; then
    release=$(install_pinned_release)
    if [[ -n $release ]]; then export DEMIARCH_RELEASE=$release; else unset DEMIARCH_RELEASE; fi
  else
    unset DEMIARCH_RELEASE
  fi
  # A DEMIARCH_REF from the environment would override the chosen channel in state.conf.
  unset DEMIARCH_REF
  # The download stays in place: the new installer runs from it.
  trap - EXIT
  exec bash "$work/demiarch/core/install.sh" "${INSTALL_ARGS[@]}"
}

# install_apply_choice CHANNEL RELEASE: keep this copy, or switch to the chosen source.
install_apply_choice() {
  local channel=$1 release=$2 source running
  source=$(install_choice_source "$channel" "$release")
  running=$(install_running_source)
  INSTALL_CHANNEL=$channel
  if [[ -n $release ]]; then
    DEMIARCH_RELEASE=$release
  elif [[ $channel != main ]]; then
    unset DEMIARCH_RELEASE
  fi
  install_choice_matches "$source" "$running" && return 0
  install_switch_source "$source" "$channel" "$release"
}

# wiz_screen_channel: ask for stable, staging, or a release tag. Sets INSTALL_CHOICE_CHANNEL
# and INSTALL_CHOICE_RELEASE. Returns 1 when the person backs out.
wiz_screen_channel() {
  local sel=0 pinned running tag rc
  pinned=$(install_pinned_release)
  running=$(install_running_source)
  local tag_default=$pinned
  case $running in
    branch:main|current) sel=0 ;;
    branch:*) sel=1 ;;
    tag:*) if [[ -z $pinned || $running == "tag:$pinned" ]]; then sel=0
           else sel=2; tag_default=${running#tag:}; fi ;;
  esac
  while true; do
    rc=0
    wiz_menu Welcome "Which demiArch do you want to install?" \
      "Stable is the latest release. Staging follows the testing branch. Nothing is downloaded unless you pick something other than what is running now." \
      "$sel" \
      "Stable|The latest stable release${pinned:+ ($pinned)}, update channel main" \
      "Staging|The staging branch, for testing what comes next" \
      "A specific release|Type a release tag, for example ${pinned:-v0.1.22}" || rc=$?
    (( rc == 0 )) || return 1
    case $WIZ_CHOICE in
      0) INSTALL_CHOICE_CHANNEL=main INSTALL_CHOICE_RELEASE=''; return 0 ;;
      1) INSTALL_CHOICE_CHANNEL=staging INSTALL_CHOICE_RELEASE=''; return 0 ;;
      2)
        if wiz_input Welcome "Which release?" \
          "Type the release tag to install, for example ${pinned:-v0.1.22}." \
          "Release tag" "$tag_default" 0 '' 0; then
          tag=$WIZ_VALUE
          [[ $tag =~ ^[0-9]+\.[0-9] ]] && tag=v$tag
          if [[ $tag =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ && $tag != *..* ]]; then
            INSTALL_CHOICE_CHANNEL=main INSTALL_CHOICE_RELEASE=$tag
            return 0
          fi
          wiz_message Welcome "That isn't a release tag" \
            "A release tag looks like ${pinned:-v0.1.22}. Nothing was changed." Back || true
        fi
        sel=2
        ;;
    esac
  done
}

# install_maybe_choose_channel: the wizard page, when the channel or version is not chosen yet.
install_maybe_choose_channel() {
  (( WIZ_ACTIVE )) || return 0
  [[ -z ${DEMIARCH_CHANNEL_CHOSEN:-} && -z $CHANNEL_FLAG_GIVEN ]] || return 0
  if wiz_screen_channel; then
    install_apply_choice "$INSTALL_CHOICE_CHANNEL" "$INSTALL_CHOICE_RELEASE"
    export DEMIARCH_CHANNEL_CHOSEN=1
  else
    wiz_quit_prompt || true
    install_maybe_choose_channel
  fi
}

if [[ -n ${DEMIARCH_LOCAL_CONF:-} ]]; then
  [[ -r $DEMIARCH_LOCAL_CONF ]] || die "DEMIARCH_LOCAL_CONF: can't read $DEMIARCH_LOCAL_CONF"
fi

# read_answer VAR "Prompt" [read options]: read one line from the terminal. Reading from
# /dev/tty matters when the script itself arrives on standard input (curl | bash), where a
# plain read would swallow the rest of the script instead of the answer.
read_answer() {
  local variable=$1 prompt=$2; shift 2
  IFS= read -r "$@" -p "$prompt" "${variable?}" < /dev/tty \
    || die "there is no terminal to answer \"$prompt\"; preset it with a DEMIARCH_ variable"
}

# ask VAR "Prompt" [default] [check]: use $VAR if it is already set, otherwise ask until the
# answer passes check. check is a function that prints the reason and fails for a bad answer.
ask() {
  local variable=$1 prompt=$2 default=${3:-} check=${4:-} reply reason
  if [[ -n ${!variable:-} ]]; then
    if [[ -n $check ]] && ! reason=$($check "${!variable}"); then die "$variable: $reason"; fi
    return 0
  fi
  while true; do
    if [[ -n $default ]]; then
      read_answer reply "$prompt [$default]: "; reply=${reply:-$default}
    else
      read_answer reply "$prompt: "
    fi
    if [[ -z $reply ]]; then warn "please type something"; continue; fi
    if [[ -n $check ]] && ! reason=$($check "$reply"); then warn "$reason"; continue; fi
    printf -v "$variable" '%s' "$reply"
    return 0
  done
}

# ask_password VAR "Prompt": hidden typing, asked twice.
ask_password() {
  local variable=$1 prompt=$2 first second
  [[ -n ${!variable:-} ]] && return
  while true; do
    read_answer first "$prompt: " -s; echo
    [[ -n $first ]] || { warn "the password can't be empty"; continue; }
    read_answer second "Type it again to be sure: " -s; echo
    [[ $first == "$second" ]] && break
    warn "those two didn't match, try again"
  done
  printf -v "$variable" '%s' "$first"
}

ok_hostname() {
  [[ $1 =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] && return
  echo "use only lowercase letters, numbers and dashes, like my-pc"; return 1
}
ok_user() {
  [[ $1 != root ]] || { echo "pick a name for yourself, not root"; return 1; }
  [[ $1 =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] && return
  echo "use only lowercase letters, numbers and dashes, starting with a letter"; return 1
}
ok_fullname() {
  [[ -z $1 ]] && return 0
  if [[ $1 == *:* || $1 == *$'\n'* || $1 == *$'\r'* || $1 =~ [[:cntrl:]] ]]; then
    echo "cannot contain colons or control characters"; return 1
  fi
  if (( ${#1} > 128 )); then
    echo "keep the display name under 128 characters"; return 1
  fi
  return 0
}
ok_timezone() {
  wiz_valid_timezone "$1" && return 0
  echo "unknown time zone; it looks like America/New_York or Europe/Paris"; return 1
}
ok_locale() {
  # A dry run on a computer without the Arch locale list (a test machine) goes by the spelling.
  # The guided pages can read DEMIARCH_LOCALE_GEN instead of /etc/locale.gen, so a dry run
  # checks that same list when it is set.
  local gen=${DEMIARCH_LOCALE_GEN:-/etc/locale.gen}
  if [[ ! -f $gen && -n $DRY_RUN && $1 =~ ^[a-z]{2,3}_[A-Z]{2}\.UTF-8$ ]]; then return 0; fi
  grep -q "^#\?$1 UTF-8" "$gen" && return
  echo "unknown language; it looks like en_US.UTF-8 or de_DE.UTF-8"; return 1
}
ok_keymap() {
  # localectl is right when systemd is running, which it is on the Arch ISO. A dry run is the
  # one mode that also runs on a machine where it isn't, and there the keymap files decide.
  if localectl list-keymaps 2>/dev/null | grep -qx -- "$1"; then return 0; fi
  local map
  map=$(find /usr/share/kbd/keymaps /usr/share/keymaps \
    \( -name "$1.map.gz" -o -name "$1.map" \) -print -quit 2>/dev/null || true)
  [[ -n $map ]] && return 0
  if [[ $1 =~ ^[a-zA-Z0-9_-]+$ ]] && ! localectl list-keymaps >/dev/null 2>&1 \
    && [[ ! -d /usr/share/kbd/keymaps && ! -d /usr/share/keymaps ]]; then
    return 0
  fi
  echo "unknown keyboard layout; try us, uk, de or fr"; return 1
}

# join_words A B C: "A, B and C".
join_words() {
  local -a words=("$@")
  case ${#words[@]} in
    0) ;;
    1) printf '%s' "${words[0]}" ;;
    *) local last=${words[-1]}; unset 'words[-1]'
       local IFS=,; printf '%s and %s' "${words[*]}" "$last" | sed 's/,/, /g' ;;
  esac
}

have_internet() { ping -c 1 -W 5 ping.archlinux.org >/dev/null 2>&1; }

# Get online: Wi-Fi from a menu, or just wait while the user plugs in a cable.
connect_internet() {
  have_internet && return
  warn "this computer isn't online, and the installer needs the internet"
  rfkill unblock wifi 2>/dev/null || true
  local wifi=${HW_WIFI_INTERFACES%% *} choice network passphrase
  until have_internet; do
    if [[ -n $wifi ]]; then
      echo "  1) Join a Wi-Fi network"
      echo "  2) I plugged in a network cable, check again"
      read_answer choice "Choose 1 or 2 [1]: "
      if [[ ${choice:-1} == 1 ]]; then
        iwctl station "$wifi" scan || true
        sleep 3
        iwctl station "$wifi" get-networks | sed 's/\x1b\[[0-9;]*m//g'
        read_answer network "Wi-Fi name: "
        read_answer passphrase "Wi-Fi password (leave empty if there is none): " -s; echo
        wiz_iwctl_connect "$wifi" "$network" "$passphrase" \
          || warn "couldn't connect, try again"
        sleep 5
      fi
    else
      read_answer choice \
        "No Wi-Fi found. Plug in a network cable, then press Enter to check again. "
    fi
  done
}

# ──────────────────────────────────────────────────────────────────────────────── pre-flight ──
# The guided pages are used on a terminal, unless the plain questions were asked for (--plain,
# --yes) or every answer is already preset.
USE_TUI=''
all_answers_preset() {
  [[ -n ${DEMIARCH_DISKS:-} && -n ${DEMIARCH_HOSTNAME:-} && -n ${DEMIARCH_USER:-} \
    && -n ${DEMIARCH_TIMEZONE:-} && -n ${DEMIARCH_LOCALE:-} && -n ${DEMIARCH_KEYMAP:-} \
    && -n ${DEMIARCH_PROFILE:-} && ( -n ${DEMIARCH_PASSWORD:-} || -n $DRY_RUN ) ]]
}
if [[ -z $NO_TUI ]] && ! all_answers_preset && wiz_available; then USE_TUI=1; fi

if [[ -n $USE_TUI ]]; then
  wiz_init
  wiz_welcome
else
cat <<'WELCOME'

  Welcome to demiArch.

  This installs Arch Linux on this computer. It asks a few questions, shows you exactly
  what it is about to do, and only then starts. Nothing is changed before you say so.
  You can stop at any time with Ctrl+C.

  demiArch always uses whole drives: the drives you pick are completely erased.

WELCOME
fi

log "Checking your computer"
[[ $EUID -eq 0 || -n $DRY_RUN ]] \
  || die "this has to run as root, which is what the Arch installer USB gives you"

hardware_detect
# The new system runs the stock linux kernel, with linux-lts installed beside it as a fallback.
# Drivers are chosen for both kernels, so NVIDIA gets the DKMS driver built for each of them.
HW_KERNELS="linux linux-lts"
hardware_choose_gpu_packages "$HW_KERNELS"

# Verify the boot mode. This script supports 64-bit UEFI only for now.
[[ $HW_BOOT_MODE == uefi ]] || die "this computer started in the old BIOS mode, which isn't \
supported yet. Restart, open the boot menu and pick the entry for the USB stick that starts \
with UEFI."
[[ $HW_UEFI_BITS == 64 ]] || die "32-bit UEFI computers aren't supported"

if [[ -n $DRY_RUN ]]; then
  (( WIZ_ACTIVE )) || echo "Dry run: not checking the internet connection or setting the clock."
else
  if (( WIZ_ACTIVE )); then wiz_wifi; else connect_internet; fi
  # Update the system clock. Package signatures and TLS need accurate time.
  timedatectl set-ntp true
  for _ in $(seq 1 30); do
    [[ $(timedatectl show -p NTPSynchronized --value) == yes ]] && break
    sleep 1
  done
fi

# ──────────────────────────────────────────────────────────────────────────────────── drives ──
# Offer only drives that can be an install target: real disks of at least 20 GB that can be
# written to, and never the USB stick the installer itself is running from. USB and other
# removable drives (SD cards, card readers) are hidden for now, so the installer stick or a
# backup drive can't be picked by mistake.
log "Which drive should demiArch use?"
live_disk=''
if hardware_on_real_root; then
  live_device=$(findmnt -no SOURCE /run/archiso/bootmnt 2>/dev/null || true)
  if [[ -n $live_device ]]; then
    live_parent=$(lsblk -dno PKNAME "$live_device" 2>/dev/null | head -n1 || true)
    live_disk=${live_parent:+/dev/$live_parent}
    [[ -n $live_disk ]] || live_disk=$live_device
  fi
fi

# contents DRIVE: what is on a drive now, in words. Shown so nobody erases the wrong
# drive by accident; the drive is erased either way.
contents() {
  local filesystems
  hardware_on_real_root || { echo "is not looked at in a dry run with test hardware"; return; }
  filesystems=$(lsblk -nro FSTYPE "$1" 2>/dev/null | grep -v '^$' | sort -u \
    | paste -sd, - | sed 's/,/, /g' || true)
  if [[ -z $filesystems ]]; then echo "looks empty"; return; fi
  [[ $filesystems == *ntfs* ]] && filesystems="$filesystems; probably Windows"
  echo "has data on it ($filesystems)"
}

CANDIDATES=() CANDIDATE_BYTES=() CANDIDATE_LABELS=() HIDDEN_REMOVABLE=' '
for index in "${!HW_DISK_NAME[@]}"; do
  [[ ${HW_DISK_READONLY[index]} == no && ${HW_DISK_NAME[index]} != "$live_disk" ]] || continue
  if [[ ${HW_DISK_KIND[index]} == usb || ${HW_DISK_REMOVABLE[index]} == yes ]]; then
    HIDDEN_REMOVABLE+="${HW_DISK_NAME[index]} "; continue
  fi
  (( HW_DISK_BYTES[index] >= 20000000000 )) || continue
  CANDIDATES+=("${HW_DISK_NAME[index]}"); CANDIDATE_BYTES+=("${HW_DISK_BYTES[index]}")
  CANDIDATE_LABELS+=("$(hardware_disk_label "$index")")
done

(( ${#CANDIDATES[@]} > 0 )) || die "I couldn't find a drive to install onto (it must be at \
least 20 GB, and not a USB or removable drive)."

pick_drives() {
  local index reply number
  echo "These are the drives in this computer:"
  echo
  for index in "${!CANDIDATES[@]}"; do
    printf '  %d) %s\n       %s, right now it %s\n' "$(( index + 1 ))" \
      "${CANDIDATE_LABELS[index]}" "${CANDIDATES[index]}" \
      "$(contents "${CANDIDATES[index]}")"
  done
  echo
  if (( ${#CANDIDATES[@]} == 1 )); then
    read_answer reply "Install onto this drive? Everything on it will be erased. [y/N]: "
    [[ $reply == [yY]* ]] || die "ok, stopping here"
    DEMIARCH_DISKS=${CANDIDATES[0]}
    return
  fi
  echo "Type the number of the drive to install onto. To join several drives into one big"
  echo "drive, type all their numbers with spaces between, like: 1 2"
  echo "Every drive you pick is completely erased."
  while true; do
    read_answer reply "Drive number(s): "
    local chosen=() seen=' ' bad=0
    for number in $reply; do
      if [[ $number =~ ^[0-9]+$ ]] && (( number >= 1 && number <= ${#CANDIDATES[@]} )) \
        && [[ $seen != *" $number "* ]]; then
        chosen+=("${CANDIDATES[number-1]}"); seen+="$number "
      else bad=1; fi
    done
    if (( bad || ${#chosen[@]} == 0 )); then
      warn "type numbers from the list above, each one only once"; continue
    fi
    DEMIARCH_DISKS="${chosen[*]}"
    return
  done
}
# The guided pages ask every question here, with Back and a review page, and set the same
# variables the plain questions below would. From then on the two ways are the same script.
if (( WIZ_ACTIVE )); then
  install_maybe_choose_channel
  wiz_questions
  hardware_choose_gpu_packages "$HW_KERNELS"
  if [[ -n $DRY_RUN ]]; then wiz_leave; else wiz_install_begin; fi
fi
[[ -n ${DEMIARCH_DISKS:-} ]] || pick_drives

read -r -a DISKS <<< "$DEMIARCH_DISKS"
(( ${#DISKS[@]} )) || die "DEMIARCH_DISKS is empty"
[[ $(printf '%s\n' "${DISKS[@]}" | sort -u | wc -l) -eq ${#DISKS[@]} ]] \
  || die "a drive is listed twice"
# Every drive, preset or picked, must be one of the candidates above, so a typo in
# DEMIARCH_DISKS can never erase the installer stick, a partition or a read-only device.
DISK_BYTES=() DISK_LABELS=()
for disk in "${DISKS[@]}"; do
  found=''
  for index in "${!CANDIDATES[@]}"; do
    [[ ${CANDIDATES[index]} == "$disk" ]] || continue
    found=$index
  done
  [[ $HIDDEN_REMOVABLE != *" $disk "* ]] || die "$disk is a USB or removable drive. demiArch \
doesn't install onto those for now; pick an internal drive: ${CANDIDATES[*]}"
  [[ -n $found ]] || die "$disk is not a drive that can be installed onto. Use a whole drive \
from this list: ${CANDIDATES[*]}"
  hardware_on_real_root && { [[ -b $disk ]] || die "$disk is not a drive"; }
  DISK_BYTES+=("${CANDIDATE_BYTES[found]}"); DISK_LABELS+=("${CANDIDATE_LABELS[found]}")
done
BOOT_DISK=${DISKS[0]}

# The space calculation for the summary.
TOTAL_BYTES=0 LARGEST_BYTES=0
for bytes in "${DISK_BYTES[@]}"; do
  (( TOTAL_BYTES += bytes ))
  (( bytes > LARGEST_BYTES )) && LARGEST_BYTES=$bytes
done
# A mirror keeps two copies, so it holds half the total, and never more than the other drives
# together can mirror of the largest one.
MIRROR_BYTES=$(( TOTAL_BYTES / 2 < TOTAL_BYTES - LARGEST_BYTES \
  ? TOTAL_BYTES / 2 : TOTAL_BYTES - LARGEST_BYTES ))

# How several drives work together.
LAYOUT=${DEMIARCH_LAYOUT:-}
if (( ${#DISKS[@]} > 1 )) && [[ -z $LAYOUT ]]; then
  echo
  echo "You picked ${#DISKS[@]} drives. How should they work together?"
  echo
  echo "  1) One big drive. You get all the space, about $(hardware_size "$TOTAL_BYTES")."
  echo "     If one of the drives ever dies, the files on both are lost."
  echo "  2) Safety mirror. Every file is kept on two drives, so you get about \
$(hardware_size "$MIRROR_BYTES")."
  echo "     If one drive dies, nothing is lost."
  echo
  while true; do
    read_answer reply "Choose 1 or 2 [1]: "
    case ${reply:-1} in
      1) LAYOUT=single; break ;;
      2) LAYOUT=raid1; break ;;
      *) warn "type 1 or 2" ;;
    esac
  done
fi
if (( ${#DISKS[@]} > 1 )); then
  [[ $LAYOUT =~ ^(single|raid0|raid1)$ ]] \
    || die "DEMIARCH_LAYOUT must be single, raid0 or raid1"
else
  LAYOUT=single
fi
case $LAYOUT in
  single) USABLE_BYTES=$TOTAL_BYTES
          if (( ${#DISKS[@]} > 1 )); then HOW="joined into one big drive"
          else HOW="a single drive"; fi ;;
  raid0)  USABLE_BYTES=$TOTAL_BYTES; HOW="joined and striped for speed, no safety copy" ;;
  raid1)  USABLE_BYTES=$MIRROR_BYTES; HOW="mirrored, every file kept on two drives" ;;
esac

# ───────────────────────────────────────────────────────────────────────────────── questions ──
log "A few questions about you"
if [[ -z ${DEMIARCH_TIMEZONE:-} ]]; then
  if [[ -n $DRY_RUN ]]; then
    timezone_guess=UTC
  else
    timezone_guess=$(curl -fsS -m 5 https://ipapi.co/timezone 2>/dev/null || true)
  fi
  wiz_valid_timezone "${timezone_guess:-}" || timezone_guess=UTC
fi

ask DEMIARCH_HOSTNAME "Name for this computer (letters, numbers, dashes)" "demiarch" ok_hostname
ask DEMIARCH_USER     "Your username (lowercase, like alex)" "" ok_user
if [[ -n ${DEMIARCH_FULLNAME:-} ]]; then
  fullname_reason=$(ok_fullname "$DEMIARCH_FULLNAME") || die "DEMIARCH_FULLNAME: $fullname_reason"
fi
if [[ -z $DRY_RUN ]]; then
  ask_password DEMIARCH_PASSWORD "Password for $DEMIARCH_USER (also used for admin tasks)"
fi
ask DEMIARCH_TIMEZONE "Time zone" "${timezone_guess:-UTC}" ok_timezone
ask DEMIARCH_LOCALE   "Language"  "en_US.UTF-8" ok_locale
ask DEMIARCH_KEYMAP   "Keyboard layout" "us" ok_keymap

# The desktop. A dry run does not ask: it plans the Hyprland desktop unless DEMIARCH_PROFILE
# was set, and it says so below. hyprland and minimal are the names the installer offers;
# floating, tiling, none, standard (the old name of floating) and native (the old name of
# tiling) still work.
PROFILE_WAS_SET=0
[[ -n ${DEMIARCH_PROFILE:-} ]] && PROFILE_WAS_SET=1
choose_profile() {
  if [[ -n ${DEMIARCH_PROFILE:-} ]]; then
    DEMIARCH_PROFILE=$(desktop_profile_name "$DEMIARCH_PROFILE")
    case $DEMIARCH_PROFILE in
      hyprland) DEMIARCH_PROFILE=floating ;;
      minimal)  DEMIARCH_PROFILE=none ;;
    esac
    case $DEMIARCH_PROFILE in
      floating|tiling|none) return 0 ;;
      *) die "DEMIARCH_PROFILE must be hyprland, minimal, floating, tiling or none" ;;
    esac
  fi
  if [[ -n $DRY_RUN ]]; then
    DEMIARCH_PROFILE=floating
    return 0
  fi
  echo
  echo "  What should be on the screen after you log in?"
  echo
  echo "  1) Hyprland. The demiArch desktop, starting in Floating. You can switch"
  echo "     to Tiling any time after you log in."
  echo "  2) Minimal. The base system only, with a text login, if you want to build"
  echo "     the rest yourself."
  echo
  local reply
  while true; do
    read_answer reply "Choose 1 or 2 [1]: "
    case ${reply:-1} in
      1) DEMIARCH_PROFILE=floating; return 0 ;;
      2) DEMIARCH_PROFILE=none; return 0 ;;
      *) warn "type 1 or 2" ;;
    esac
  done
}
choose_profile
# The default apps left out, by module name; unknown names are an error, not ignored.
# Not set at all: the new-install defaults (#183). Set, even empty: exactly the apps named.
if [[ ! -v DEMIARCH_SKIP_APPS ]]; then
  DEMIARCH_SKIP_APPS=$DEMIARCH_DEFAULT_OFF_APPS
fi
if [[ -n ${DEMIARCH_SKIP_APPS:-} ]]; then
  for app in ${DEMIARCH_SKIP_APPS//,/ }; do
    [[ " $DEMIARCH_OPTIONAL_APPS ghostty " == *" $app "* ]] \
      || die "DEMIARCH_SKIP_APPS can name: $DEMIARCH_OPTIONAL_APPS ghostty (not $app)"
  done
fi
DEMIARCH_SKIP_APPS=$(desktop_skipped_apps)
[[ $DEMIARCH_PROFILE == none ]] && DEMIARCH_SKIP_APPS=
# Optional local AI assistant (#610). Missing means the hardware default for a new install.
if [[ $DEMIARCH_PROFILE == none ]]; then
  DEMIARCH_LOCAL_ASSISTANT=no
elif [[ ! -v DEMIARCH_LOCAL_ASSISTANT ]]; then
  DEMIARCH_LOCAL_ASSISTANT=$(hardware_assistant_default_on)
fi
case ${DEMIARCH_LOCAL_ASSISTANT,,} in
  yes|on|1|true) DEMIARCH_LOCAL_ASSISTANT=yes ;;
  no|off|0|false) DEMIARCH_LOCAL_ASSISTANT=no ;;
  *) die "DEMIARCH_LOCAL_ASSISTANT must be yes or no (not $DEMIARCH_LOCAL_ASSISTANT)" ;;
esac
# Additional apps: only when chosen. Leave the variable unset otherwise, as before.
if [[ -v DEMIARCH_EXTRA_APPS ]]; then
  extra_allowed=" $(desktop_extra_app_ids) "
  extra_raw=${DEMIARCH_EXTRA_APPS//,/ }
  for app in $extra_raw; do
    [[ $extra_allowed == *" $app "* ]] \
      || die "DEMIARCH_EXTRA_APPS can name:$extra_allowed(not $app)"
  done
  DEMIARCH_EXTRA_APPS=$(desktop_extra_apps)
  if [[ $DEMIARCH_PROFILE == none ]]; then unset DEMIARCH_EXTRA_APPS; fi
fi
if [[ $DEMIARCH_PROFILE != none ]]; then
  profile_problem=$(desktop_profile_ready "$DEMIARCH_PROFILE") || die "$profile_problem"
fi

# ────────────────────────────────────────────────────────────────────────────────────── plan ──
# Partition names: /dev/sda1 but /dev/nvme0n1p1 and /dev/mmcblk0p1.
partition() {
  if [[ $1 == *[0-9] ]]; then printf '%sp%s' "$1" "$2"; else printf '%s%s' "$1" "$2"; fi
}
ESP=$(partition "$BOOT_DISK" 1)
# The ESP is partition 1 in Simple mode. Advanced mode sets its planned number.
ESP_PART=1
# The first disk holds the ESP, so its btrfs partition is number 2. Other disks are all btrfs.
BTRFS_PARTITIONS=("$(partition "$BOOT_DISK" 2)")
for disk in "${DISKS[@]:1}"; do BTRFS_PARTITIONS+=("$(partition "$disk" 1)"); done
ROOT=${BTRFS_PARTITIONS[0]}
# Several devices become one filesystem. Metadata is mirrored whenever there are two or more
# devices; the data profile follows the chosen layout.
if (( ${#DISKS[@]} > 1 )); then
  MKFS_BTRFS=(mkfs.btrfs -f -L demiarch -d "$LAYOUT" -m raid1 "${BTRFS_PARTITIONS[@]}")
else
  MKFS_BTRFS=(mkfs.btrfs -f -L demiarch "$ROOT")
fi
SUBVOLUMES=(@ @home @log @pkg @snapshots)

# Only what is needed to boot and to log in comfortably goes in here, plus the microcode and
# graphics drivers this computer needs. Everything else is installed later by demiArch itself.
PACKAGES=(
  base linux linux-lts linux-lts-headers
  limine efibootmgr
  networkmanager
  btrfs-progs snapper snap-pac
  sudo base-devel git
  nano man-db man-pages texinfo
  zram-generator
)
[[ -z $HW_FIRMWARE ]] || PACKAGES+=("$HW_FIRMWARE")
[[ -z $HW_MICROCODE ]] || PACKAGES+=("$HW_MICROCODE")
read -r -a gpu_packages <<< "$HW_GPU_PACKAGES"
PACKAGES+=("${gpu_packages[@]}")
# 32-bit drivers for Steam and Wine games, from multilib, unless local.conf turns them off.
if [[ $HW_LIB32_DRIVERS == yes ]]; then
  read -r -a lib32_packages <<< "$HW_GPU_PACKAGES_32BIT"
  PACKAGES+=("${lib32_packages[@]}")
fi

# What the new system's hardware.conf records about its own storage and boot.
HW_ROOT_FILESYSTEM=btrfs HW_BOOTLOADER=limine
HW_STORAGE_DISKS=${DISKS[*]} HW_STORAGE_LAYOUT=$LAYOUT

# ─────────────────────────────────────────────────────────────────────────────────── confirm ──
log "Here is what will happen"
echo
echo "  Computer name:  $DEMIARCH_HOSTNAME"
if [[ -n ${DEMIARCH_FULLNAME:-} ]]; then echo "  Your account:   $DEMIARCH_USER ($DEMIARCH_FULLNAME)"; else echo "  Your account:   $DEMIARCH_USER"; fi
echo "  Time zone:      $DEMIARCH_TIMEZONE"
echo "  Language:       $DEMIARCH_LOCALE, keyboard $DEMIARCH_KEYMAP"
case $DEMIARCH_PROFILE in
  none)     echo "  Desktop:        Minimal, the base system only, with a text login" ;;
  floating) echo "  Desktop:        Hyprland (the demiArch desktop, starting in Floating)" ;;
  tiling)   echo "  Desktop:        Hyprland (the demiArch desktop, starting in Tiling)" ;;
esac
echo "  This computer:  $HW_CHASSIS, $HW_CPU_VENDOR processor, \
graphics ${HW_GPU_VENDORS:-none}"
echo
printf '  \033[1;31mThese drives will be completely erased:\033[0m\n'
for index in "${!DISKS[@]}"; do
  echo "    - ${DISK_LABELS[index]}"
  echo "      ${DISKS[index]}, right now it $(contents "${DISKS[index]}")"
done
echo "  They will be set up as ${HOW}, with about $(hardware_size "$USABLE_BYTES") of space \
for you."
echo
printf '  \033[1;31mEverything on those drives is lost for good: every partition,\n'
printf '  every operating system and every file. Nothing is kept.\033[0m\n'
echo "  Other drives in this computer are not touched."
if [[ $HW_NVIDIA_SUPPORTED == no ]]; then
  echo
  warn "this NVIDIA card is older than the current driver supports. The open nouveau driver \
runs it after the install; $HW_GPU_AUR from the AUR is the full driver for it."
  if [[ $HW_GPU_HYBRID == yes ]]; then
    warn "on this hybrid laptop the integrated GPU runs the screen either way; programs run \
on the NVIDIA GPU with DRI_PRIME=1 until the AUR driver is installed."
  fi
fi
echo

if [[ -n $DRY_RUN ]]; then
  log "Dry run: the full plan"
  echo
  echo "  Partitions (GPT):"
  echo "    $ESP  1 GiB  EFI system partition, FAT32, mounted at /boot"
  echo "    $ROOT  rest of $BOOT_DISK  btrfs"
  for disk in "${DISKS[@]:1}"; do echo "    $(partition "$disk" 1)  all of $disk  btrfs"; done
  echo
  echo "  Commands, in order:"
  echo "    wipefs --all --force  every partition, then the whole drive: ${DISKS[*]}"
  echo "    sfdisk  new GPT on each drive, as listed above"
  echo "    mkfs.fat -F 32 $ESP"
  echo "    ${MKFS_BTRFS[*]}"
  echo "    btrfs subvolume create  ${SUBVOLUMES[*]}"
  echo "    mount  @ at /mnt, @home /home, @log /var/log, @pkg /var/cache/pacman/pkg,"
  echo "           @snapshots /.snapshots (noatime,compress=zstd), $ESP at /boot"
  pacstrap_options=-K
  [[ $HW_LIB32_DRIVERS == yes ]] && pacstrap_options="-C <copy with multilib> -K"
  echo "    pacstrap $pacstrap_options /mnt ${PACKAGES[*]}" | fold -s -w 92 \
    | sed '2,$ s/^/      /'
  echo
  echo "  Graphics: ${HW_GPU_PACKAGES:-none}" | fold -s -w 92 | sed '2,$ s/^/    /'
  if [[ $HW_LIB32_DRIVERS == yes ]]; then
    echo "  32-bit graphics: $HW_GPU_PACKAGES_32BIT"
    echo "  Multilib: switched on in /etc/pacman.conf, for the installer and the new system"
  else
    echo "  32-bit graphics: none (turned off with LIB32_DRIVERS=no)"
  fi
  [[ -z $HW_GPU_AUR ]] || echo "  Later, from the AUR: $HW_GPU_AUR (nouveau until then)"
  [[ -z $HW_GPU_OFFLOAD ]] || echo "  Second GPU: run programs on it with $HW_GPU_OFFLOAD"
  [[ -z $HW_NVIDIA_DRIVER ]] \
    || echo "  Initramfs: the kms hook is removed, so nouveau never loads ahead of \
$HW_NVIDIA_DRIVER"
  echo "  Initramfs: the btrfs hook is added"
  echo "  Bootloader: Limine, root=UUID=<new btrfs> rootflags=subvol=@ rw$(kernel_cmdline_extra)"
  echo "  Toolbox: core/ copied to /usr/local/lib/demiarch, demiarch linked into /usr/local/bin"
  if [[ -n $INSTALL_CHANNEL ]]; then
    echo "  Machine state: /etc/demiarch/state.conf (desktop $DEMIARCH_PROFILE, account \
${DEMIARCH_USER:-<asked>}, channel $INSTALL_CHANNEL, updates follow ${DEMIARCH_REF:-$INSTALL_CHANNEL})"
  else
    echo "  Machine state: /etc/demiarch/state.conf (desktop $DEMIARCH_PROFILE, account \
${DEMIARCH_USER:-<asked>}, updates follow ${DEMIARCH_REF:-$DEMIARCH_DEFAULT_REF})"
  fi
  echo "  Later: demiarch update brings the toolbox, the system and the desktop up to date"
  if [[ $DEMIARCH_PROFILE == none ]]; then
    echo "  Desktop: Minimal. The new system boots to a text login."
  else
    if [[ $DEMIARCH_PROFILE == tiling ]]; then
      echo "  Desktop: Hyprland (the demiArch desktop, starting in Tiling), installed inside the new system"
    else
      echo "  Desktop: Hyprland (the demiArch desktop, starting in Floating), installed inside the new system"
    fi
    echo "    demiarch install --profile $DEMIARCH_PROFILE --yes"
    echo "    modules: $(desktop_wanted_modules "$DEMIARCH_PROFILE" | tr '\n' ' ')" \
      | fold -s -w 92 | sed '2,$ s/^/    /'
    [[ -z $DEMIARCH_SKIP_APPS ]] || echo "    default apps turned off: $DEMIARCH_SKIP_APPS"
    [[ -z ${DEMIARCH_EXTRA_APPS:-} ]] || echo "    extra apps: $DEMIARCH_EXTRA_APPS"
    echo "    Official repositories, plus vetted AUR packages (packages/aur-vetted.list: brave-origin-bin)."
    echo "    Hyprland plugins are built at the first login (no password needed)."
    echo "    Hyprland layers: hyprland visuals input binds mode rules plugins autostart (.lua)"
    echo "    hardware layer: generated from the detected monitors and graphics"
    if (( ! PROFILE_WAS_SET )); then
      echo "    A real install asks which desktop. This dry run assumes the floating one."
    fi
  fi
  echo
  echo "  /etc/demiarch/hardware.conf in the new system:"
  hardware_conf | sed 's/^/    /'
  echo
  echo "Dry run: nothing was changed. A real install would now ask you to type  erase  to wipe"
  echo "$(join_words "${DISKS[@]}")."
  exit 0
fi

if [[ ${DEMIARCH_YES:-} != yes ]] && (( ! WIZ_CONFIRMED )); then
  confirmation=''
  read_answer confirmation "Type  erase  to wipe $(join_words "${DISKS[@]}") and install, \
or press Ctrl+C to cancel: "
  [[ $confirmation == erase ]] || die "you didn't type erase, so nothing was done"
fi

CHANGED=1

# ──────────────────────────────────────────────────────────────────────────────── partitions ──
log "Erasing and partitioning"
umount -R /mnt 2>/dev/null || true
# Let go of anything the live system may have switched on from the old contents: swap, LVM
# volume groups and RAID arrays. None of it is kept.
swapoff -a || true
vgchange -an >/dev/null 2>&1 || true
mdadm --stop --scan >/dev/null 2>&1 || true
for disk in "${DISKS[@]}"; do
  # Old partitions first, so no filesystem signature survives at a familiar offset, then the
  # partition table itself (wipefs clears both GPT copies and the protective MBR).
  while read -r name type; do
    [[ $type == part ]] && wipefs --all --force "$name"
  done < <(lsblk -lnpo NAME,TYPE "$disk")
  wipefs --all --force "$disk"
done
# First disk: 1 GiB EFI system partition, then btrfs on the rest.
sfdisk "$BOOT_DISK" <<SFDISK
label: gpt
size=1GiB, type=U, name="ESP"
type=L, name="btrfs"
SFDISK
# Other disks: one btrfs partition spanning the disk.
for disk in "${DISKS[@]:1}"; do
  sfdisk "$disk" <<SFDISK
label: gpt
type=L, name="btrfs"
SFDISK
done
udevadm settle

log "Formatting"
mkfs.fat -F 32 "$ESP"
"${MKFS_BTRFS[@]}"
udevadm settle

# Subvolumes. The log, the package cache and the snapshots get their own, so a rollback of @
# leaves them alone.
log "Creating subvolumes"
mount "$ROOT" /mnt
for subvolume in "${SUBVOLUMES[@]}"; do btrfs subvolume create "/mnt/$subvolume"; done
umount /mnt

log "Mounting"
MOUNT_OPTIONS=noatime,compress=zstd
mount -o "$MOUNT_OPTIONS,subvol=@" "$ROOT" /mnt
mount --mkdir -o "$MOUNT_OPTIONS,subvol=@home"      "$ROOT" /mnt/home
mount --mkdir -o "$MOUNT_OPTIONS,subvol=@log"       "$ROOT" /mnt/var/log
mount --mkdir -o "$MOUNT_OPTIONS,subvol=@pkg"       "$ROOT" /mnt/var/cache/pacman/pkg
mount --mkdir -o "$MOUNT_OPTIONS,subvol=@snapshots" "$ROOT" /mnt/.snapshots
mount --mkdir "$ESP" /mnt/boot

# shellcheck source=core/lib/install-system.sh
source "$REPOSITORY_DIRECTORY/core/lib/install-system.sh"
install_system_after_mount
